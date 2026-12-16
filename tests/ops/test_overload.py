import io
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from ops import overload
from ops.azcli import OpsError

ENV = {"AZURE_SUBSCRIPTION_ID": "sub-1", "AZURE_RESOURCE_GROUP": "rg-amalend"}
POLICY = (
    "<policies>\r\n\t<inbound>\r\n\t\t<base />\r\n"
    '\t\t<set-header name="x-product" exists-action="override"><value>analyst</value></set-header>\r\n'
    '\t\t<llm-token-limit counter-key="@(context.Product.Id)" tokens-per-minute="200000" '
    'estimate-prompt-tokens="false" remaining-tokens-header-name="x-ratelimit-remaining-tokens" />\r\n'
    "\t</inbound>\r\n\t<backend>\r\n\t\t<base />\r\n\t</backend>\r\n</policies>"
)


def _policy_runner(fake_runner, xml=POLICY, *, apim='["apim-amalend"]', put_error=None, ignore=()):
    """APIM 제품 정책을 흉내 낸다. PUT 본문은 호출 중에 읽는다(rest_put이 끝나면 임시 파일을 지운다)."""

    class PolicyRunner(fake_runner):
        def __init__(self):
            super().__init__(ENV)
            self.xml = xml
            self.puts: list[str] = []
            self.put_formats: list[str] = []
            self.events: list[str] = []
            self.put_errors = list(put_error or [])
            self.on("az", "apim", "list", results=[apim])

        def __call__(self, args, *, stream=False):
            args = list(args)
            if args[:2] == ["az", "rest"]:
                self.calls.append(args)
                method = args[args.index("--method") + 1]
                if method == "get":
                    # 실제 APIM은 Accept: application/json이 없거나 format=rawxml이면 BOM 붙은 XML 본문을 돌려준다.
                    if "Accept=application/json" not in args or "--url-parameters" in args:
                        return "\ufeff" + self.xml
                    return json.dumps({"properties": {"format": "xml", "value": self.xml}})
                body = json.loads(Path(args[args.index("--body") + 1][1:]).read_text(encoding="utf-8"))
                value = body["properties"]["value"]
                self.put_formats.append(body["properties"]["format"])
                self.puts.append(value)
                self.events.append(f"put:{overload.read_tpm(value)}")
                if self.put_errors:
                    error = self.put_errors.pop(0)
                    if error is not None:
                        raise error
                if len(self.puts) - 1 not in ignore:
                    self.xml = value
                return "{}"
            return super().__call__(args, stream=stream)

    return PolicyRunner()


def test_replace_tpm_only_changes_limit():
    changed = overload.replace_tpm(POLICY, 25000)
    assert overload.read_tpm(POLICY) == 200000
    assert overload.read_tpm(changed) == 25000
    assert changed == POLICY.replace('tokens-per-minute="200000"', 'tokens-per-minute="25000"')


@pytest.mark.parametrize("xml", [
    "<policies><inbound><base /></inbound></policies>",
    POLICY.replace("<base />", '<llm-token-limit counter-key="x" tokens-per-minute="1" />', 1),
    POLICY.replace(' tokens-per-minute="200000"', ""),
])
def test_replace_tpm_requires_single_limit(xml):
    with pytest.raises(OpsError):
        overload.replace_tpm(xml, 25000)
    with pytest.raises(OpsError):
        overload.read_tpm(xml)


def test_policy_url_and_json_get(fake_runner):
    runner = _policy_runner(fake_runner)
    assert overload.get_tpm(runner) == 200000
    get = runner.commands("az", "rest")[0]
    url = get[get.index("--url") + 1]
    assert url == ("https://management.azure.com/subscriptions/sub-1/resourceGroups/rg-amalend/providers/"
                   "Microsoft.ApiManagement/service/apim-amalend/products/gw-analyst/policies/policy"
                   "?api-version=2024-05-01")
    # az.cmd는 & 를 명령 구분자로 해석하므로 URL에 쿼리를 더 붙이지 않는다.
    assert "&" not in url


def test_set_tpm_verifies_after_put(fake_runner):
    runner = _policy_runner(fake_runner)
    assert overload.set_tpm(runner, 25000) == 200000
    assert 'tokens-per-minute="25000"' in runner.puts[0]
    assert runner.xml == runner.puts[0]
    assert runner.put_formats == ["xml"]  # 조회한 형식 그대로 되돌려 쓴다

    stuck = _policy_runner(fake_runner, ignore=(0,))
    with pytest.raises(OpsError, match="25000"):
        overload.set_tpm(stuck, 25000)


def test_apim_name_requires_single(fake_runner):
    for listing in ("[]", '["a", "b"]'):
        runner = _policy_runner(fake_runner, apim=listing)
        with pytest.raises(OpsError, match="APIM"):
            overload.get_tpm(runner)


def _fake_load(runner, tmp_path, seen, error=None):
    def load(r, **kw):
        seen.append(kw)
        runner.events.append(f"load:{overload.read_tpm(runner.xml)}")
        if error:
            raise error
        (tmp_path / "run.json").write_text('{"run_id": "load-1"}', encoding="utf-8")
        return SimpleNamespace(run_id="load-1", out_dir=tmp_path, summary={})
    return load


def test_overload_runs_and_restores(fake_runner, tmp_path):
    runner = _policy_runner(fake_runner)
    seen, sleeps = [], []
    sleep = sleeps.append
    result = overload.run_overload(runner, load_fn=_fake_load(runner, tmp_path, seen), sleep=sleep,
                                   poll_wait=1)
    assert runner.events == ["put:25000", "load:25000", "put:200000"]
    assert runner.puts[-1] == POLICY
    assert seen[0]["count"] == 24 and seen[0]["interval_s"] == 5 and seen[0]["poll_wait"] == 1
    assert seen[0]["sleep"] is sleep and sleeps[0] == 30
    meta = json.loads((tmp_path / "run.json").read_text(encoding="utf-8"))
    assert meta["run_id"] == "load-1"
    assert meta["fault"] == {"scenario": "analyst-overload", "product": "gw-analyst", "tpm": 25000,
                             "original_tpm": 200000, "reverted": True}
    assert result.run_id == "load-1"


def test_overload_restores_on_failure(fake_runner, tmp_path):
    runner = _policy_runner(fake_runner)
    with pytest.raises(OpsError, match="Job 실패"):
        overload.run_overload(runner, load_fn=_fake_load(runner, tmp_path, [], OpsError("Job 실패")),
                              sleep=lambda s: None)
    assert runner.events[-1] == "put:200000" and runner.xml == POLICY
    assert not (tmp_path / "run.json").exists()

    # 낮추는 PUT이 응답 없이 실패해도(적용 여부 불명) 원복한다.
    lowered_failed = _policy_runner(fake_runner, put_error=[OpsError("timeout")])
    with pytest.raises(OpsError, match="timeout"):
        overload.run_overload(lowered_failed, load_fn=_fake_load(lowered_failed, tmp_path, []),
                              sleep=lambda s: None)
    assert lowered_failed.events == ["put:25000", "put:200000"] and lowered_failed.xml == POLICY


def test_overload_verifies_restored_tpm(fake_runner, tmp_path):
    runner = _policy_runner(fake_runner, ignore=(1,))  # 원복 PUT이 반영되지 않은 상황
    with pytest.raises(OpsError, match="수동 원복: python -m ops fault tpm 200000"):
        overload.run_overload(runner, load_fn=_fake_load(runner, tmp_path, []), sleep=lambda s: None)
    meta = json.loads((tmp_path / "run.json").read_text(encoding="utf-8"))
    assert "fault" not in meta


def test_cli_fault_tpm_and_status(monkeypatch, fake_runner):
    import ops.cli as cli

    runner = _policy_runner(fake_runner)
    monkeypatch.setattr(cli.faults, "status", lambda r: {"source": "off", "policy": "off"})
    out = io.StringIO()
    assert cli.main(["fault", "tpm"], runner=runner, out=out) == 0
    assert cli.main(["fault", "tpm", "25000"], runner=runner, out=out) == 0
    assert cli.main(["fault", "status"], runner=runner, out=out) == 0
    text = out.getvalue()
    assert "gw-analyst TPM: 200000" in text
    assert "gw-analyst TPM: 200000 → 25000" in text
    assert "analyst-tpm: 25000" in text

    seen = {}

    def fake_overload(r, **kw):
        seen.update(kw)
        return SimpleNamespace(run_id="load-1", summary={"reached": 24, "submitted": 24})
    monkeypatch.setattr(cli.overload, "run_overload", fake_overload)
    monkeypatch.setattr(cli.faults, "run_scenario", lambda *a, **k: pytest.fail("컨테이너 앱 시나리오로 가면 안 됨"))
    assert cli.main(["fault", "run", "analyst-overload"], runner=runner, out=out) == 0
    assert "analyst-overload 완료" in out.getvalue() and "load-1" in out.getvalue()
