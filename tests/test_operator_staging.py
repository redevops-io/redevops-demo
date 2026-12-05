"""Write capabilities stage unless a valid `_approval` is presented, and refuse arguments outside the allowlists.

Every runner here is a fake that records argv; nothing shells out.
"""
import pathlib

import pytest

fastapi = pytest.importorskip("fastapi")
from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

import missions.harden_images as hm  # noqa: E402
from agentic_os.mission.types import MissionState  # noqa: E402
from demo_common import demo_approval as da  # noqa: E402
from demo_common.authority import SIM_POLICY_NAME, sim_operator_policy  # noqa: E402
from demo_common.demo_approval import DemoApprovalDriver  # noqa: E402
from operators.agentic_compliance.operator import build_compliance_operator  # noqa: E402
from operators.agentic_privacy.operator import build_privacy_operator  # noqa: E402
from operators.edge_sentinel.operator import build_edge_sentinel_operator  # noqa: E402
from operators.operate.operator import build_operate_operator  # noqa: E402


def control_headers() -> dict:
    """The caller credential an operator's /invoke requires (kernel >= v0.4.0); conftest sets a throwaway token for every test."""
    import os
    return {"Authorization": "Bearer " + os.environ["AGENTIC_OS_CONTROL_TOKEN"]}

REPO = pathlib.Path(__file__).resolve().parents[1]
FIX = {"action": "raise_memory", "deployment": "outreach-engine", "namespace": "default", "to": "512Mi"}
FINDINGS = [{"workload": "outreach-engine", "control": "run-as-non-root"}]
PII = [{"bucket": "demo-bucket", "object": "a.csv"}]


class Recorder:
    def __init__(self):
        self.calls = []

    def __call__(self, argv, cwd=None):
        self.calls.append(list(argv))
        return (0, "ok", "")


def _client(op, *, sim_policy=True):
    """Mount the operator as operators/service.py does in simulation: under the demo's simulation policy, which lists
    the operator's own capabilities and waives no approval (kernel >= v0.7.0 refuses a side-effecting /invoke that has
    neither an envelope, an execution authorization nor such a policy)."""
    if sim_policy:
        op.test_policy = sim_operator_policy(op)
    app = FastAPI()
    app.include_router(op.router())
    return TestClient(app)


def _post(c, cap, inputs):
    return c.post("/invoke", json={"capability": cap, "inputs": inputs}, headers=control_headers())


def _invoke(c, cap, inputs):
    return _post(c, cap, inputs).json()["result"]


class FakeEcr:
    def start_image_scan(self, **_):
        return {}

    def describe_image_scan_findings(self, **_):
        return {"imageScanFindings": {"findingSeverityCounts": {}, "findings": []}}


def _ops():
    rec = Recorder()
    return rec, {
        "sentinel.harden": (build_edge_sentinel_operator(ecr=FakeEcr(), run=rec), {}),
        "sentinel.rollout": (build_edge_sentinel_operator(ecr=FakeEcr(), run=rec), {}),
        "incident.remediate": (build_operate_operator(run=rec), {"fix": FIX}),
        "compliance.remediate": (build_compliance_operator(run=rec), {"findings": FINDINGS}),
        "privacy.remediate": (build_privacy_operator(run=rec), {"findings": PII}),
    }


@pytest.mark.parametrize("cap", ["sentinel.harden", "sentinel.rollout", "incident.remediate",
                                 "compliance.remediate", "privacy.remediate"])
def test_direct_invoke_stages_without_running(cap):
    rec, ops = _ops()
    op, inputs = ops[cap]
    r = _invoke(_client(op), cap, inputs)
    assert r["status"] == "pending_approval" and r["executed"] is False
    assert rec.calls == []


@pytest.mark.parametrize("cap", ["sentinel.harden", "sentinel.rollout", "incident.remediate",
                                 "compliance.remediate", "privacy.remediate"])
def test_control_token_alone_is_refused_and_runs_nothing(cap):
    """Without an envelope, an execution authorization or a simulation policy, a side-effecting call is refused (403)
    before it is even staged, and the caller is not told why."""
    rec, ops = _ops()
    op, inputs = ops[cap]
    r = _post(_client(op, sim_policy=False), cap, {**inputs, "_approval": True})
    assert r.status_code == 403 and "execution authorization required" in r.text
    assert rec.calls == []


def test_simulation_policy_lists_only_the_operators_capabilities_and_waives_nothing():
    _, ops = _ops()
    for cap, (op, _) in ops.items():
        pol = sim_operator_policy(op)
        assert pol.name == SIM_POLICY_NAME and pol.unapproved == () and pol.compensate == ()
        assert set(pol.allow) == {c.name for c in op.manifest.capabilities} and cap in pol.allow
        assert not pol.anonymous_operators


@pytest.mark.parametrize("cap", ["sentinel.harden", "sentinel.rollout", "incident.remediate",
                                 "compliance.remediate", "privacy.remediate"])
def test_forged_approval_marker_over_http_still_stages(cap):
    rec, ops = _ops()
    op, inputs = ops[cap]
    r = _invoke(_client(op), cap, {**inputs, "_approval": True})
    assert r["status"] == "pending_approval" and rec.calls == []


@pytest.mark.parametrize("cap,extra", [("sentinel.harden", {}), ("sentinel.rollout", {}),
                                       ("incident.remediate", {}), ("compliance.remediate", {})])
def test_valid_approval_runs_the_capability(cap, extra):
    rec, ops = _ops()
    op, inputs = ops[cap]
    r = op.invoke(cap, {**inputs, "_approval": {"approved": True}}, "")
    assert r.get("status") != "pending_approval" and rec.calls


@pytest.mark.parametrize("cap,bad", [
    ("sentinel.harden", {"registry": "evil.example/x"}),
    ("sentinel.harden", {"context": "/"}),
    ("sentinel.harden", {"repo": "a;b"}),
    ("sentinel.harden", {"tag": "x y"}),
    ("sentinel.rollout", {"deployment": "other"}),
    ("sentinel.rollout", {"namespace": "kube-system"}),
    ("incident.remediate", {"fix": {**FIX, "namespace": "kube-system"}}),
    ("incident.remediate", {"fix": {**FIX, "deployment": "other"}}),
    ("incident.remediate", {"fix": {**FIX, "action": "delete"}}),
    ("incident.remediate", {"fix": {**FIX, "to": "--x"}}),
    ("compliance.remediate", {"findings": [{"workload": "a b", "control": "c"}]}),
    ("privacy.remediate", {"findings": ["x"]}),
])
def test_disallowed_arguments_are_refused_even_when_approved(cap, bad):
    rec, ops = _ops()
    op, inputs = ops[cap]
    for approval in (None, {"approved": True}):
        inp = {**inputs, **bad, **({"_approval": approval} if approval else {})}
        r = op.invoke(cap, inp, "")
        assert r["status"] == "refused" and r["executed"] is False
    assert rec.calls == []


def test_allowlist_can_be_extended_by_env(monkeypatch):
    monkeypatch.setenv("DEMO_ALLOWED_NAMESPACES", "demo-ns")
    rec, ops = _ops()
    op, _ = ops["sentinel.rollout"]
    r = op.invoke("sentinel.rollout", {"namespace": "demo-ns", "_approval": {"approved": True}}, "")
    assert r.get("status") != "refused" and rec.calls


def test_rollout_declares_approval_and_compensation():
    caps = {c.name: c for c in build_edge_sentinel_operator(ecr=FakeEcr(), run=Recorder()).manifest.capabilities}
    r = caps["sentinel.rollout"]
    assert r.approval_required is True and r.compensation.supported is False


def test_service_defaults_to_simulation(monkeypatch):
    import importlib
    monkeypatch.delenv("SIM", raising=False)
    monkeypatch.setenv("OPERATOR", "edge-sentinel")
    import operators.service as svc
    importlib.reload(svc)
    assert svc.SIM is True


def test_compose_binds_loopback_and_defaults_to_simulation():
    text = (REPO / "deploy" / "compose.demo.yml").read_text()
    assert "${SIM:-1}" in text
    ports = [ln.strip() for ln in text.splitlines() if ln.strip().startswith("ports:")]
    assert ports and all('"127.0.0.1:' in p for p in ports)


def test_auto_approval_driver_still_completes_the_staged_mission(tmp_path, monkeypatch):
    monkeypatch.setattr(da, "_binding_dir", lambda: str(tmp_path / "bind"))
    for k in da._REAL_CREDENTIAL_ENV:
        monkeypatch.delenv(k, raising=False)
    env = {da.ENV_MODE: "isolated", da.ENV_TENANT: "demo-sandbox", da.ENV_ENVIRONMENT: "isolated-demo",
           da.ENV_ALLOWLIST: str(REPO / "deploy" / "demo-allowlist.json")}
    sim = hm.SimEcrEnv()
    rt = hm.build_runtime(sim)
    m = hm.create_harden_mission(rt, tenant="demo-sandbox")
    assert m.state == MissionState.WAITING_HUMAN and sim.hardened is False
    drv = DemoApprovalDriver(rt, env=env, receipts_path=str(tmp_path / "r.jsonl"), home=str(tmp_path / "home"))
    assert drv.enabled
    drv.drive(m.id)
    assert m.state == MissionState.SUCCEEDED and sim.hardened and sim.restarted


def test_auto_approval_driver_disabled_leaves_mission_staged(tmp_path):
    sim = hm.SimEcrEnv()
    rt = hm.build_runtime(sim)
    m = hm.create_harden_mission(rt, tenant="demo-sandbox")
    drv = DemoApprovalDriver(rt, env={}, receipts_path=str(tmp_path / "r.jsonl"), home=str(tmp_path / "home"))
    assert not drv.enabled
    assert m.state == MissionState.WAITING_HUMAN and sim.hardened is False


@pytest.mark.parametrize("raw,expected", [
    (None, True), ("1", True), ("0", False), ("true", True), ("True", True), ("yes", True), ("", True),
    ("0 ", True), (" 0", True), ("00", True), ("false", True), ("off", True),
])
def test_sim_switch_only_exact_zero_is_real(raw, expected):
    from demo_common.simmode import sim_enabled
    env = {} if raw is None else {"SIM": raw}
    assert sim_enabled(env) is expected


@pytest.mark.parametrize("cap,bad", [
    ("sentinel.harden", {"tag": "latest\n"}),
    ("sentinel.harden", {"repo": "outreach-engine\n"}),
    ("sentinel.rollout", {"deployment": "outreach-engine\n"}),
    ("incident.remediate", {"fix": {**FIX, "to": "512Mi\n"}}),
    ("compliance.remediate", {"findings": [{"workload": "outreach-engine\n", "control": "c"}]}),
    ("compliance.remediate", {"findings": [{"workload": "outreach-engine", "control": "c\n"}]}),
])
def test_trailing_newline_values_are_refused(cap, bad):
    rec, ops = _ops()
    op, inputs = ops[cap]
    r = op.invoke(cap, {**inputs, **bad, "_approval": {"approved": True}}, "")
    assert r["status"] == "refused" and rec.calls == []


@pytest.mark.parametrize("marker", [True, "yes", 1, [1], {}])
def test_non_marker_approval_values_stage(marker):
    rec, ops = _ops()
    op, inputs = ops["sentinel.rollout"]
    r = op.invoke("sentinel.rollout", {**inputs, "_approval": marker}, "")
    assert r["status"] == "pending_approval" and rec.calls == []


def test_root_compose_binds_loopback():
    text = (REPO / "compose.yml").read_text()
    assert '"127.0.0.1:8080:8000"' in text
