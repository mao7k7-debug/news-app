"""RSS を取得して site/news.json を作る。標準ライブラリのみ使用。"""
import json
import sys
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path

# 配信元を増減したいときはここを編集する（ジャンル名: [(表示名, RSSのURL), ...]）
NHK = "https://news.web.nhk/n-data/conf/na/rss/"
FEEDS = {
    "国内・社会": [("NHK 社会", NHK + "cat1.xml"), ("NHK 政治", NHK + "cat4.xml")],
    "IT・AI": [
        ("ITmedia AI+", "https://rss.itmedia.co.jp/rss/2.0/aiplus.xml"),
        ("ITmedia NEWS", "https://rss.itmedia.co.jp/rss/2.0/news_bursts.xml"),
        ("Publickey", "https://www.publickey1.jp/atom.xml"),
    ],
    "経済・国際": [("NHK 経済", NHK + "cat5.xml"), ("NHK 国際", NHK + "cat6.xml")],
    "金融・投資": [
        ("NHK 経済", NHK + "cat5.xml"),
        ("東洋経済", "https://toyokeizai.net/list/feed/rss"),
        ("ITmedia ビジネス", "https://rss.itmedia.co.jp/rss/2.0/business.xml"),
        ("Yahoo!経済", "https://news.yahoo.co.jp/rss/topics/business.xml"),
        ("日本銀行", "https://www.boj.or.jp/rss/whatsnew.xml"),
        ("金融庁", "https://www.fsa.go.jp/fsaNewsListAll_rss2.xml"),
    ],
}
PER_GENRE = 60
# このジャンルは、見出しに次の言葉を含む記事だけを載せる
KEYWORDS = {"金融・投資": (
    "株", "日経平均", "TOPIX", "ダウ", "ナスダック", "市場", "相場", "円安", "円高", "為替", "ドル", "金利", "利上げ", "利下げ",
    "日銀", "金融政策", "金融市場", "FRB", "国債", "債券", "投資", "NISA", "iDeCo", "投信", "ファンド", "配当", "決算", "増益", "減益",
    "最高益", "赤字", "黒字", "上方修正", "下方修正", "上場", "IPO", "TOB", "MBO", "買収", "合併", "統合", "原油", "金価格",
    "GDP", "物価", "景気", "暗号資産", "ビットコイン",
)}
NHK_MAIN = NHK + "cat0.xml"   # NHKの主要ニュース（トップ3の目安）
BOOKMARK_GENRES = {"IT・AI"}  # はてなブックマーク数を目安にするジャンル
BOOKMARK_API = "https://bookmark.hatenaapis.com/count/entries"
SAME_TOPIC = 0.2              # 見出しがこれ以上似ていたら同じ話題とみなす
OUTPUT = Path(__file__).parent / "site" / "news.json"


def parse_date(text):
    try:
        if text[:4].isdigit():  # 2026-12-21T15:05:17Z 形式
            date = datetime.fromisoformat(text.replace("Z", "+00:00"))
        else:  # Tue, 22 Dec 2026 12:00:00 +0900 形式
            date = parsedate_to_datetime(text)
    except (ValueError, TypeError):
        return None
    if date.tzinfo is None:
        return None
    return date.astimezone(timezone.utc)


def parse_feed(data, source):
    items = []
    for node in ET.fromstring(data).iter():
        if node.tag.split("}")[-1] not in ("item", "entry"):
            continue
        fields = {}
        for child in node:
            name = child.tag.split("}")[-1]
            value = (child.text or "").strip()
            if name == "link" and not value:  # Atom は href 属性にURLがある
                if child.get("rel", "alternate") != "alternate":
                    continue
                value = child.get("href", "")
            fields.setdefault(name, value)
        title, link = fields.get("title", ""), fields.get("link", "")
        if not title or not link.startswith(("https://", "http://")):
            continue
        date = parse_date(fields.get("pubDate") or fields.get("published")
                          or fields.get("date") or fields.get("updated") or "")
        items.append({"title": title, "link": link, "source": source,
                      "date": date.isoformat() if date else ""})
    return items


def fetch(url):
    request = urllib.request.Request(url, headers={"User-Agent": "news-reader"})
    with urllib.request.urlopen(request, timeout=30) as response:
        return response.read()


def bigrams(title):
    text = "".join(c for c in title.lower() if c.isalnum())
    return {text[i:i + 2] for i in range(len(text) - 1)}


def similar(a, b):
    """見出しの2文字ずつの重なりで、同じ話題かどうかを大まかに判定する。"""
    x, y = bigrams(a), bigrams(b)
    return bool(x and y) and len(x & y) / len(x | y) >= SAME_TOPIC


def bookmark_counts(links):
    """はてなブックマーク数（読者が保存した数）を50件ずつ調べる。"""
    counts = {}
    for start in range(0, len(links), 50):
        query = urllib.parse.urlencode([("url", link) for link in links[start:start + 50]])
        counts.update(json.loads(fetch(BOOKMARK_API + "?" + query)))
    return counts


def pick_top(items, main_links, counts, words=()):
    """直近24時間の記事から、見ておきたい3件を選ぶ。

    優先順：相場を動かしやすい言葉の数（金融・投資のみ） → NHK主要ニュース → はてなブックマーク数 → 関連記事の多さ → 新しさ
    """
    since = (datetime.now(timezone.utc) - timedelta(hours=24)).isoformat()
    recent = [i for i in items if i["date"] >= since] or items
    scored = []
    for item in recent:
        is_main = item["link"] in main_links
        count = counts.get(item["link"], 0)
        related = sum(similar(item["title"], o["title"]) for o in recent if o is not item)
        hits = [word for word in words if word in item["title"]]
        if hits:
            reason = "注目語：" + "・".join(hits[:2])
        elif is_main:
            reason = "NHK主要ニュース"
        elif count:
            reason = f"はてなブックマーク {count}件"
        elif related:
            reason = f"関連記事 {related}件"
        else:
            reason = "新着から"
        scored.append(((len(hits), is_main, count, related, item["date"]), dict(item, reason=reason)))

    top = []
    for _, item in sorted(scored, key=lambda pair: pair[0], reverse=True):
        if not any(similar(item["title"], chosen["title"]) for chosen in top):  # 同じ話題は1件だけ
            top.append(item)
        if len(top) == 3:
            break
    return top


# トップ3で優先する、相場を動かしやすい言葉（このジャンルだけ）
MARKET_WORDS = {"金融・投資": (
    "日経平均", "株価", "円相場", "利上げ", "利下げ", "政策金利", "金融政策", "長期金利", "FRB", "決算", "上方修正", "下方修正",
    "最高益", "TOB", "買収", "上場", "増配", "減配", "自社株", "原油", "GDP", "物価指数",
)}


def matches(genre, title):
    words = KEYWORDS.get(genre)
    text = title.replace("株式会社", "")  # 社名の「株」には反応させない
    return not words or any(word in text for word in words)


def main():
    try:
        main_links = {i["link"] for i in parse_feed(fetch(NHK_MAIN), "NHK")}
    except Exception as error:  # 取れなくても他の目安で選べる
        main_links = set()
        print(f"NG NHK 主要: {error}", file=sys.stderr)

    genres, failed = [], []
    for genre, feeds in FEEDS.items():
        items = {}
        for source, url in feeds:
            try:
                found = parse_feed(fetch(url), source)
                if not found:
                    raise ValueError("記事が0件")
                for item in found:
                    if matches(genre, item["title"]):
                        items.setdefault(item["link"], item)
                print(f"OK {source}: {len(found)}件")
            except Exception as error:  # 1つ失敗しても残りは続ける
                failed.append(source)
                print(f"NG {source}: {error}", file=sys.stderr)
        newest = sorted(items.values(), key=lambda i: i["date"], reverse=True)
        counts = {}
        if genre in BOOKMARK_GENRES:
            try:
                counts = bookmark_counts([i["link"] for i in newest])
            except Exception as error:
                print(f"NG はてなブックマーク: {error}", file=sys.stderr)
        genres.append({"name": genre, "items": newest[:PER_GENRE],
                       "top": pick_top(newest, main_links, counts, MARKET_WORDS.get(genre, ()))})

    if not any(g["items"] for g in genres):
        sys.exit("すべての取得に失敗したため、news.json は更新しません")

    OUTPUT.parent.mkdir(exist_ok=True)
    result = {"updated": datetime.now(timezone.utc).isoformat(), "failed": failed, "genres": genres}
    OUTPUT.write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")


if __name__ == "__main__":
    main()
