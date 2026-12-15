"""문서함 업로드 요청의 모양: 파일 이름은 주소에, 내용은 본문에 그대로."""


def raw(name: str, data: bytes, headers: dict | None = None) -> dict:
    return {"params": {"filename": name}, "content": data,
            "headers": {**(headers or {}), "Content-Type": "application/octet-stream"}}
