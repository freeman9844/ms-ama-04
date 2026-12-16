"""분석 연결(gw-analyst) 과부하 시나리오: APIM 제품 정책의 TPM을 낮추고 부하를 건 뒤 finally로 원복한다."""
from __future__ import annotations

import json
import re
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from ops import opsrun
from ops.azcli import OpsError, Runner, rest_put
from ops.faults import _context

ANALYST_PRODUCT = "gw-analyst"
API_VERSION = "2024-05-01"
_LIMIT = re.compile(r"<llm-token-limit\b[^>]*>")
_TPM = re.compile(r"""(\btokens-per-minute\s*=\s*)(["'])(\d+)\2""")


@dataclass(frozen=True)
class Overload:
    name: str = "analyst-overload"
    product: str = ANALYST_PRODUCT
    tpm: int = 25000
    count: int = 24
    interval_s: float = 5
    settle_s: float = 30  # 정책 갱신이 게이트웨이에 퍼질 시간


OVERLOAD = Overload()


def policy_url(env: dict[str, str], apim: str, product: str) -> str:
    return (f"https://management.azure.com/subscriptions/{env['AZURE_SUBSCRIPTION_ID']}"
            f"/resourceGroups/{env['AZURE_RESOURCE_GROUP']}/providers/Microsoft.ApiManagement/service/{apim}"
            f"/products/{product}/policies/policy?api-version={API_VERSION}")


def apim_name(az: Runner, group: str) -> str:
    names = json.loads(az(["az", "apim", "list", "-g", group, "--query", "[].name", "-o", "json"]) or "[]")
    if len(names) != 1:
        raise OpsError(f"{group}의 APIM이 하나가 아닙니다: {names}")
    return names[0]


def _limit(xml: str) -> re.Match[str]:
    limits = list(_LIMIT.finditer(xml))
    if len(limits) != 1:
        raise OpsError(f"llm-token-limit 요소가 하나가 아닙니다({len(limits)}개)")
    tpms = list(_TPM.finditer(limits[0].group(0)))
    if len(tpms) != 1:
        raise OpsError("llm-token-limit에 tokens-per-minute 속성이 하나가 아닙니다")
    return limits[0]


def read_tpm(xml: str) -> int:
    return int(_TPM.search(_limit(xml).group(0)).group(3))


def replace_tpm(xml: str, tpm: int) -> str:
    limit = _limit(xml)
    element = _TPM.sub(lambda m: f"{m.group(1)}{m.group(2)}{tpm}{m.group(2)}", limit.group(0))
    return xml[:limit.start()] + element + xml[limit.end():]


def _policy(runner: Runner, product: str) -> tuple[Runner, str]:
    az, group, env = _context(runner)
    return az, policy_url(env, apim_name(az, group), product)


def _get_policy(az: Runner, url: str) -> tuple[str, str]:
    # Accept 헤더가 없거나 format=rawxml이면 APIM이 BOM 붙은 XML 본문을 돌려주고, az가 cp949 콘솔 출력에서 죽는다.
    raw = az(["az", "rest", "--method", "get", "--url", url, "--headers", "Accept=application/json"])
    props = json.loads(raw)["properties"]
    return props["format"], props["value"]


def _get_xml(az: Runner, url: str) -> str:
    return _get_policy(az, url)[1]


def _put_verified(az: Runner, url: str, xml: str, product: str, fmt: str) -> None:
    expected = read_tpm(xml)
    rest_put(az, url, {"properties": {"format": fmt, "value": xml}})
    actual = read_tpm(_get_xml(az, url))
    if actual != expected:
        raise OpsError(f"{product} TPM이 반영되지 않았습니다: 기대 {expected}, 조회 {actual}")


def get_tpm(runner: Runner, product: str = ANALYST_PRODUCT) -> int:
    az, url = _policy(runner, product)
    return read_tpm(_get_xml(az, url))


def set_tpm(runner: Runner, tpm: int, product: str = ANALYST_PRODUCT) -> int:
    """TPM을 바꾸고 다시 읽어 확인한다. 이전 값을 돌려준다."""
    az, url = _policy(runner, product)
    fmt, xml = _get_policy(az, url)
    previous = read_tpm(xml)
    _put_verified(az, url, replace_tpm(xml, tpm), product, fmt)
    return previous


def run_overload(runner: Runner, *, scenario: Overload = OVERLOAD, load_fn: Callable[..., Any] = opsrun.load,
                 sleep: Callable[[float], None] = time.sleep, **job_kw: Any) -> Any:
    az, url = _policy(runner, scenario.product)
    fmt, original = _get_policy(az, url)
    original_tpm = read_tpm(original)
    failure: BaseException | None = None
    try:
        # 낮추는 PUT이 실패해도(적용 여부 불명) finally에서 원래 XML로 되돌린다.
        _put_verified(az, url, replace_tpm(original, scenario.tpm), scenario.product, fmt)
        sleep(scenario.settle_s)
        result = load_fn(runner, count=scenario.count, interval_s=scenario.interval_s, sleep=sleep, **job_kw)
    except BaseException as err:
        failure = err
        raise
    finally:
        try:
            _put_verified(az, url, original, scenario.product, fmt)
        except Exception as err:  # 조회 응답 해석 오류(JSON·키)도 원복 실패로 알린다
            raise OpsError(f"{scenario.product} TPM 원복 실패. 수동 원복: python -m ops fault tpm {original_tpm}"
                           f"\n{err}") from (failure or err)
    opsrun.update_meta(result.out_dir, {"fault": {
        "scenario": scenario.name, "product": scenario.product, "tpm": scenario.tpm,
        "original_tpm": original_tpm, "reverted": True}})
    return result
