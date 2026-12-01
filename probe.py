import io, sys, urllib.request
from pypdf import PdfReader
ids = "72139 76269 70768 96657 133940 71866 71836 116594 88674 86734 73593 188793 72142 169646 169647 96647 85520".split()
for i in ids:
    url = f"https://www.fda.gov/media/{i}/download"
    req = urllib.request.Request(url, headers={"User-Agent": "quorum-corpus/0.1 (+https://github.com/tylersexton-dev/quorum)"})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            body = r.read(); ctype = r.headers.get("content-type")
        pdf = PdfReader(io.BytesIO(body))
        first = " ".join((pdf.pages[0].extract_text() or "").split())[:300]
        print(f"{i}\t{ctype}\t{len(body)}\t{len(pdf.pages)}p\t{pdf.metadata.title if pdf.metadata else None}\t{first}")
    except Exception as e:
        print(f"{i}\tERROR\t{e!r}")
