"""저장·전송되는 오류 문자열. pydantic 검증 오류는 입력값을 빼고 위치와 유형만 남긴다."""

from pydantic import ValidationError


def safe_error(e: BaseException, limit: int = 300) -> str:
    if isinstance(e, ValidationError):
        errors = e.errors(include_input=False, include_url=False, include_context=False)
        parts = ", ".join(f"{'.'.join(map(str, err['loc']))}({err['type']})" for err in errors)
        return f"ValidationError: {len(errors)}개 오류: {parts}"[:limit]
    return f"{type(e).__name__}: {e}"[:limit]
