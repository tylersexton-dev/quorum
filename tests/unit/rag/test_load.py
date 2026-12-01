from pathlib import Path

import pytest
from support.pdfs import make_pdf

from quorum.rag.load import MAX_FILE_BYTES, LoadError, SourceFormat, is_loadable, load_file


def pdf_with_text(text: str) -> bytes:
    stream = f"BT /F1 12 Tf 10 50 Td ({text}) Tj ET".encode()
    bodies = [
        b"<</Type/Catalog/Pages 2 0 R>>",
        b"<</Type/Pages/Kids[3 0 R]/Count 1>>",
        (
            b"<</Type/Page/Parent 2 0 R/MediaBox[0 0 300 100]/Contents 4 0 R"
            b"/Resources<</Font<</F1 5 0 R>>>>>>"
        ),
        b"<</Length %d>>\nstream\n%s\nendstream" % (len(stream), stream),
        b"<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>",
    ]
    out = b"%PDF-1.4\n"
    offsets = []
    for number, body in enumerate(bodies, start=1):
        offsets.append(len(out))
        out += b"%d 0 obj\n%s\nendobj\n" % (number, body)
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(bodies) + 1)
    out += b"".join(b"%010d 00000 n \n" % offset for offset in offsets)
    out += b"trailer<</Root 1 0 R/Size %d>>\nstartxref\n%d\n%%%%EOF\n" % (len(bodies) + 1, xref)
    return out


@pytest.fixture
def root(tmp_path: Path) -> Path:
    folder = tmp_path / "corpus"
    folder.mkdir()
    return folder


def test_markdown_loads_with_its_first_heading_as_title(root: Path) -> None:
    (root / "label.md").write_text("intro\n\n# Veltrazine Label\n\nbody", encoding="utf-8")

    doc = load_file(root / "label.md", root)

    assert (doc.title, doc.format, doc.source_uri) == (
        "Veltrazine Label",
        SourceFormat.MARKDOWN,
        "corpus/label.md",
    )
    assert doc.text.endswith("body")


def test_text_without_a_heading_takes_its_file_stem_as_title(root: Path) -> None:
    (root / "notes.txt").write_text("just words", encoding="utf-8")

    assert load_file(root / "notes.txt", root).title == "notes"


def test_html_title_comes_from_the_title_element_and_text_is_the_raw_source(root: Path) -> None:
    source = "<html><head><title> Patient  Page </title></head><body><p>hi</p></body></html>"
    (root / "page.html").write_text(source, encoding="utf-8")

    doc = load_file(root / "page.html", root)

    assert (doc.title, doc.text, doc.format) == ("Patient Page", source, SourceFormat.HTML)


def test_pdf_text_is_extracted(root: Path) -> None:
    (root / "leaflet.pdf").write_bytes(pdf_with_text("Storage below 25 C"))

    doc = load_file(root / "leaflet.pdf", root)

    assert "Storage below 25 C" in doc.text
    assert (doc.title, doc.format) == ("leaflet", SourceFormat.PDF)


def test_a_broken_pdf_is_a_load_error(root: Path) -> None:
    (root / "bad.pdf").write_bytes(b"not a pdf at all")

    with pytest.raises(LoadError):
        load_file(root / "bad.pdf", root)


def test_a_byte_order_mark_is_not_part_of_the_text(root: Path) -> None:
    (root / "bom.txt").write_bytes(b"\xef\xbb\xbfhello")

    assert load_file(root / "bom.txt", root).text == "hello"


def test_invalid_utf8_is_a_load_error(root: Path) -> None:
    (root / "latin.txt").write_bytes(b"caf\xe9")

    with pytest.raises(LoadError):
        load_file(root / "latin.txt", root)


@pytest.mark.parametrize("name", ["data.json", "run.sh", "image.png", "noextension"])
def test_other_suffixes_are_refused(root: Path, name: str) -> None:
    (root / name).write_text("x", encoding="utf-8")

    assert not is_loadable(root / name)
    with pytest.raises(LoadError):
        load_file(root / name, root)


def test_a_file_over_20_mb_is_refused(root: Path) -> None:
    with (root / "huge.txt").open("wb") as handle:
        handle.truncate(MAX_FILE_BYTES + 1)

    with pytest.raises(LoadError, match="limit"):
        load_file(root / "huge.txt", root)


def test_a_file_of_exactly_20_mb_is_accepted(root: Path) -> None:
    (root / "edge.txt").write_bytes(b"a" * MAX_FILE_BYTES)

    assert len(load_file(root / "edge.txt", root).text) == MAX_FILE_BYTES


def test_a_path_outside_the_root_is_refused(root: Path, tmp_path: Path) -> None:
    (tmp_path / "secret.txt").write_text("outside", encoding="utf-8")

    with pytest.raises(LoadError, match="outside"):
        load_file(root / ".." / "secret.txt", root)


def test_a_symlink_that_leaves_the_root_is_refused(root: Path, tmp_path: Path) -> None:
    (tmp_path / "secret.txt").write_text("outside", encoding="utf-8")
    (root / "link.txt").symlink_to(tmp_path / "secret.txt")

    with pytest.raises(LoadError, match="outside"):
        load_file(root / "link.txt", root)


def test_a_symlink_inside_the_root_is_followed(root: Path) -> None:
    (root / "real.txt").write_text("inside", encoding="utf-8")
    (root / "alias.txt").symlink_to(root / "real.txt")

    assert load_file(root / "alias.txt", root).source_uri == "corpus/real.txt"


def test_pdf_margin_line_numbers_do_not_reach_the_text(root: Path) -> None:
    lines = [f"{number} Recommendation sentence {number % 7}x." for number in range(40, 80)]
    (root / "draft.pdf").write_bytes(make_pdf(lines))

    doc = load_file(root / "draft.pdf", root)

    assert "Recommendation sentence" in doc.text
    assert not any(f"{number} Recommendation" in doc.text for number in range(40, 80))
