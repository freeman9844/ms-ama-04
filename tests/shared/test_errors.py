from pydantic import BaseModel, ValidationError

from shared.errors import safe_error


class _Contact(BaseModel):
    email: int
    phone: int


def test_validation_error_omits_input_values():
    try:
        _Contact(email="kim.secret@example.com", phone="010-1234-5678")
    except ValidationError as e:
        text = safe_error(e)
    assert text.startswith("ValidationError: 2개 오류: ")
    assert "email(int_parsing)" in text and "phone(int_parsing)" in text
    assert "kim.secret@example.com" not in text and "010-1234-5678" not in text


def test_other_errors_keep_type_and_message():
    assert safe_error(ValueError("x" * 400)) == "ValueError: " + "x" * 288


def test_limit_applies():
    assert safe_error(RuntimeError("abc"), limit=5) == "Runti"
