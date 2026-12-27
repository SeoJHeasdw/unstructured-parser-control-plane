# 파서 플로우 표본

`교정성적서_한쪽.pdf`는 파서 플로우 화면(문서 처리 › 파서 플로우)의 PDF 흐름이 따라가는 합성 문서입니다. 덮어 둔 이전 값, 쪽 너비에서 바뀐 줄, 선이 없는 표, 글자가 그림에만 있는 명판을 한 쪽에 모았습니다. 실제 조직·설비와 관계가 없습니다.

`backend/.venv/bin/python samples/fixture_builder/parser_flow.py`로 PDF와 화면의 쪽 그림(`frontend/src/assets/parser-flow-page.png`)을 함께 다시 만듭니다. 글의 자리를 바꾸면 `backend/app/parser_flow.py`의 `box`도 고칩니다(`tests/test_parser_flow.py`가 대조).
