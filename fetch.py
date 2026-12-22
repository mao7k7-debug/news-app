"""RSS を取得して site/news.json を作る。標準ライブラリのみ使用。"""
import json
import sys
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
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
}
PER_GENRE = 60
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


def main():
    genres, failed = [], []
    for genre, feeds in FEEDS.items():
        items = {}
        for source, url in feeds:
            try:
                request = urllib.request.Request(url, headers={"User-Agent": "news-reader"})
                with urllib.request.urlopen(request, timeout=30) as response:
                    found = parse_feed(response.read(), source)
                if not found:
                    raise ValueError("記事が0件")
                for item in found:
                    items.setdefault(item["link"], item)
                print(f"OK {source}: {len(found)}件")
            except Exception as error:  # 1つ失敗しても残りは続ける
                failed.append(source)
                print(f"NG {source}: {error}", file=sys.stderr)
        newest = sorted(items.values(), key=lambda i: i["date"], reverse=True)
        genres.append({"name": genre, "items": newest[:PER_GENRE]})

    if not any(g["items"] for g in genres):
        sys.exit("すべての取得に失敗したため、news.json は更新しません")

    OUTPUT.parent.mkdir(exist_ok=True)
    result = {"updated": datetime.now(timezone.utc).isoformat(), "failed": failed, "genres": genres}
    OUTPUT.write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")


if __name__ == "__main__":
    main()
