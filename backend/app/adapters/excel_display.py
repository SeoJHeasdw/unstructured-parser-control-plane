"""Docling Excel 처리기의 형식 옵션: 표 칸의 숫자를 Excel 화면 표기(app/xlsx_format.display)로 쓴다.
이 옵션으로 만든 변환기에만 적용된다. Docling 모듈의 함수는 바꾸지 않는다."""
from app.xlsx_format import display
from app.xlsx_numfmt import format_id


def excel_format_option():
    from docling.backend import msexcel_backend
    from docling.document_converter import ExcelFormatOption

    class DisplayExcelBackend(msexcel_backend.MsExcelDocumentBackend):
        def _find_table_bounds(self, sheet, **kwargs):
            table, visited = super()._find_table_bounds(sheet, **kwargs)
            left, top = table.anchor
            epoch = getattr(getattr(sheet.parent, "epoch", None), "year", 1900) == 1904
            for item in table.data:
                # 칸 그림은 글자가 없다. 해석하지 못한 서식(None)은 Docling 표기를 둔다.
                cell = None if item.image is not None else sheet._cells.get((top + item.row + 1, left + item.col + 1))
                shown = display(cell.value, cell.number_format, number_id=format_id(cell), epoch_1904=epoch) if cell is not None else None
                if shown is not None:
                    item.text = shown
            return table, visited

    return ExcelFormatOption(backend=DisplayExcelBackend)
