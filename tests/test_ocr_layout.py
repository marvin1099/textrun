import sys
from types import SimpleNamespace

from textrun.backends.ocr import extract_text


def test_ocr_uses_tesseract_spacing_with_existing_configuration(monkeypatch):
    calls = []

    def image_to_data(**kwargs):
        calls.append(kwargs)
        return (
            "level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\t"
            "left\ttop\twidth\theight\tconf\ttext\n"
            "5\t1\t1\t1\t1\t1\t10\t10\t30\t12\t95\tFirst\n"
            "5\t1\t1\t1\t1\t2\t45\t10\t30\t12\t95\trow\n"
            "5\t1\t1\t1\t2\t1\t10\t26\t30\t12\t95\tWrapped\n"
            "5\t1\t1\t1\t2\t2\t45\t26\t30\t12\t95\trow\n"
            "5\t1\t1\t1\t3\t1\t10\t60\t55\t12\t95\tHeading\n"
        )

    monkeypatch.setitem(
        sys.modules,
        "pytesseract",
        SimpleNamespace(
            image_to_data=image_to_data,
            image_to_string=lambda **kwargs: "First row\nWrapped row\nHeading",
        ),
    )
    config = {
        "chain": ["tesseract"],
        "backends": {
            "tesseract": {
                "type": "library",
                "library": "pytesseract",
                "function": "image_to_string",
                "args": {"image": "{image_path}", "lang": "{language}"},
            },
        },
    }
    context = {"image_path": "shot.png", "language": "eng"}
    result = extract_text(config, context)
    assert result.success
    assert result.output == "First row\nWrapped row\n\nHeading"
    assert extract_text({**config, "layout": False}, context).output == (
        "First row\nWrapped row\nHeading"
    )
    assert len(calls) == 1
    assert calls[0]["image"] == "shot.png"
    assert calls[0]["lang"] == "eng"
    assert calls[0]["config"] == ""
