"""static/index.html 을 github.io 용(docs/index.html)으로 만든다. 화면을 고친 뒤 실행해서 함께 올린다."""
import re
from pathlib import Path

root = Path(__file__).resolve().parent.parent
html = (root / "static" / "index.html").read_text(encoding="utf-8")
# 이 PC용 가짜 로그인은 빼고, Supabase 연결(cloud.js)을 그 자리에 넣는다
html, n = re.subn(r"<!-- 간단한 로그인 화면.*?</script>", '<script src="cloud.js"></script>', html, count=1, flags=re.S)
assert n == 1, "login block not found"
(root / "docs" / "index.html").write_text(html, encoding="utf-8", newline="\n")
print("docs/index.html", len(html))