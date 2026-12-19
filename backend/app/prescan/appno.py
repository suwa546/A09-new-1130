from __future__ import annotations

import re

APPLICATION_NO_PATTERN = re.compile(r"A\d{10}")
IMEI_PATTERN = re.compile(r"\d{15}")


def luhn_digit(digits: str) -> int:
    total = 0
    for i, ch in enumerate(reversed(digits)):
        d = int(ch)
        if i % 2 == 0:
            d *= 2
            if d > 9:
                d -= 9
        total += d
    return (10 - total % 10) % 10


def make_application_no(serial: int) -> str:
    if not 0 < serial < 10**9:
        raise ValueError("serial out of range")
    body = f"{serial:09d}"
    return f"A{body}{luhn_digit(body)}"


def is_valid_application_no(text: str) -> bool:
    return bool(APPLICATION_NO_PATTERN.fullmatch(text)) and luhn_digit(text[1:10]) == int(text[10])


def is_valid_imei(text: str) -> bool:
    return bool(IMEI_PATTERN.fullmatch(text)) and luhn_digit(text[:14]) == int(text[14])
