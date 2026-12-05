"""What authorises the demo's side effects, and who approves its gates (agentic-os >= v0.7.0).

The kernel runs a side-effecting step only when the owner's authority envelope covers it, or, outside the production
profile, when an explicit, named ``AuthorityTestPolicy`` lists it. It records an approval only from an authenticated
principal. This module is the one place the demo decides either:

* **Simulated runs** (``sim=True``, the $0 default): every operator talks to an in-process simulator, so the mission
  runtime runs under :data:`SIM_POLICY`, a named test policy the kernel writes into each mission log. An operator
  service in simulation answers ``/invoke`` under :func:`sim_operator_policy`, which lists that operator's own
  capabilities and waives no approval: an ``approval_required`` capability still needs the kernel's signed approval.
* **Real runs** (``sim=False``): authority comes from the caller's configuration only, the kernel's durable authority
  store named by ``AGENTIC_OS_AUTHORITY_DB`` (:func:`configured_authority`). Without it, side effects are refused.

Both test policies are refused by the kernel in the production profile.
"""
from __future__ import annotations

from agentic_os.mission.authority import authority_from_env
from agentic_os.mission.authority_policy import AuthorityTestPolicy
from agentic_os.mission.principal import AuthenticatedPrincipal, PrincipalRequired, principal_of_signed_in

SIM_POLICY_NAME = "redevops-demo-sim"
SIM_REASON = "simulated operators ($0): every capability talks to an in-process simulator, no cloud or cluster is touched"

#: the mission runtime's authority for simulated runs (approvals are still required, and still need a principal)
SIM_POLICY = AuthorityTestPolicy.allow_all(SIM_POLICY_NAME, SIM_REASON, anonymous_operators=False)


def sim_operator_policy(operator) -> AuthorityTestPolicy:
    """An operator service's ``/invoke`` authority in simulation: exactly its own capabilities, no approval waived."""
    caps = tuple(sorted(c.name for c in operator.manifest.capabilities))
    return AuthorityTestPolicy(name=SIM_POLICY_NAME, reason=SIM_REASON, allow=caps)


def configured_authority():
    """The owner's authority for a real run: the kernel's durable store (``AGENTIC_OS_AUTHORITY_DB``), or None."""
    return authority_from_env()


def runtime_authority(sim: bool, *, authority=None, test_policy=None) -> dict:
    """The ``MissionRuntime`` keyword arguments that say what authorises side effects. An explicit ``authority`` or
    ``test_policy`` wins; otherwise simulated runs use :data:`SIM_POLICY` and real runs the configured store."""
    if authority is not None or test_policy is not None:
        return {k: v for k, v in (("authority", authority), ("test_policy", test_policy)) if v is not None}
    if sim:
        return {"test_policy": SIM_POLICY}
    guard = configured_authority()
    return {"authority": guard} if guard is not None else {}


def require_principal(principal, *, action: str = "approve") -> AuthenticatedPrincipal:
    """A gate is decided by a named, authenticated principal; refuse before the kernel is touched otherwise."""
    if not isinstance(principal, AuthenticatedPrincipal):
        raise PrincipalRequired(f"{action}: pass the AuthenticatedPrincipal who decides "
                                f"(got {type(principal).__name__})")
    return principal


def operator_principal(who: str, tenant: str, *, method: str) -> AuthenticatedPrincipal:
    """The principal of an operator this process has just identified (a person at the demo's terminal, or the standing
    preauthorization of the isolated-demo allowlist), limited to one tenant. ``who``, ``tenant`` and ``method`` are
    required: nothing is filled in, and an all-tenant identity is never issued here."""
    if not str(who or "").strip():
        raise PrincipalRequired("say who is deciding (a non-empty id)")
    if not isinstance(tenant, str) or not tenant.strip():
        raise PrincipalRequired("say which tenant the principal acts for (a non-empty tenant)")
    return principal_of_signed_in(str(who), tenant, method=method)
