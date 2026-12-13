"""Convert SEC EDGAR HTML exhibits to plain text: one paragraph per block, table rows as ' | ' lines."""
import re
import sys
from pathlib import Path

from bs4 import BeautifulSoup

BLOCK = {"p", "div", "br", "tr", "li", "h1", "h2", "h3", "h4", "h5", "h6", "table"}


def convert(html: str) -> str:
    soup = BeautifulSoup(html, "lxml")
    for t in soup(["script", "style", "head"]):
        t.decompose()
    for tr in soup.find_all("tr"):
        cells = [" ".join(td.get_text(" ", strip=True).split()) for td in tr.find_all(["td", "th"])]
        cells = [c for c in cells if c]
        tr.replace_with(soup.new_string("\n" + " | ".join(cells) + "\n"))
    for tag in soup.find_all(BLOCK):
        tag.insert_before("\n")
        tag.insert_after("\n")
    text = soup.get_text("")
    text = text.replace("\xa0", " ").replace("​", "")
    lines = [" ".join(l.split()) for l in text.splitlines()]
    out, blank = [], 0
    for l in lines:
        if not l:
            blank += 1
            continue
        if blank and out:
            out.append("")
        blank = 0
        out.append(l)
    return "\n".join(out)


if __name__ == "__main__":
    src, dst = Path(sys.argv[1]), Path(sys.argv[2])
    dst.mkdir(parents=True, exist_ok=True)
    for f in sorted(src.iterdir()):
        raw = f.read_bytes().decode("utf-8", errors="replace")
        (dst / (f.stem + ".txt")).write_text(convert(raw))
        print(f.name, "->", len(raw), "chars html")
