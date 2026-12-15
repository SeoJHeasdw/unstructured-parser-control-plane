"""PDFium은 같은 프로세스에서 여러 스레드가 동시에 호출할 수 없다."""
import json
import sys


def extract(data):
    import pypdfium2 as pdfium

    pages = []
    pdf = pdfium.PdfDocument(data)
    for page in pdf:
        textpage = page.get_textpage()
        pages.append(textpage.get_text_bounded().strip())
        textpage.close()
        page.close()
    pdf.close()
    return pages


def render(data, page_number):
    import io
    import pypdfium2 as pdfium

    with pdfium.PdfDocument(data) as pdf:
        page = pdf[page_number - 1]
        scale = min(3, 2100 / max(page.get_size()))
        bitmap = page.render(scale=scale)
        out = io.BytesIO()
        bitmap.to_pil().save(out, format="PNG")
        bitmap.close()
        page.close()
        return out.getvalue()


if __name__ == "__main__":
    try:
        data = sys.stdin.buffer.read()
        if len(sys.argv) == 2:
            sys.stdout.buffer.write(render(data, int(sys.argv[1])))
        else:
            sys.stdout.buffer.write(json.dumps(extract(data), ensure_ascii=False).encode())
    except ImportError:
        sys.exit(2)
