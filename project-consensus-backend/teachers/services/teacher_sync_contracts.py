"""Explicit reader contracts for immutable, previously applied teacher plans.

A producer hash is provenance, not a schema inferred from an arbitrary SHA256.
Only the verified historical producers below and this installed code's
producer are supported.  Register another historical producer after checking
its complete input/ledger semantics; never reseal an applied plan to upgrade it.
"""
from __future__ import annotations

from dataclasses import dataclass
import re
from types import MappingProxyType


LEGACY_PROFILE_CODE = "33ef414963425b1023fe6f92359162cf2f5b7c3e34108ae15cce995fabda2ba4"
PROFILE_RELEASE_F914 = "f914368c2de863b74adec71fff03881a57cb3a3e4a7453f7a8ebef10e4362c67"
PROFILE_RELEASE_D79 = "d79d15515d2cdd29326d9c20c453f0b70c17dc4a8a90e365dc38390f86e4c654"
PROFILE_RELEASE_4A39 = "4a39ead2c93f7ef5ff576e650aba856ff069c4e40a980e6f6c2830c59f75577f"
TEACHER_RELEASE_R6_MAIN = "1e599787d8f0da4ce92114d4a8d97958f371e64066c099b29a80d1b3f0966899"
TEACHER_RELEASE_R6_CANDIDATE = "8a306339b1c85049fc153572bf5d1960e8c03d4ab25192705aee56ab26c19222"
TEACHER_RELEASE_FBC = "fbc41f88dfe6e16d7e77584a9a38216fec4df6511213e9e37f21dc4f931ce726"
TEACHER_RELEASE_R5 = "890298f42cdfdecad82f278daace4990d682529dd8ace20e2ddf6452f3d154a2"
TEACHER_RELEASE_R4 = "0ba596e8686ac868ecbc57c7b2c938f89bea2dfb5224fc9b190d2555660e6877"
TEACHER_RELEASE_BILINGUAL_R6 = "39b1c8671f15f8352f3d387b30e52bc63be6acc8fd4b3fd2ed6f96ca7f1c53b9"
TEACHER_RELEASE_ROLE_R7 = "42d329a5b9e79c37f1c85f3a63c3d5a8aca34bde412e9ab98f466cecede1b392"
TEACHER_RELEASE_R38 = "5f251d00d3052b8ca7eaa466195d15df47addc02f66a99808f508fce525e59d4"
SHA256 = re.compile(r"[0-9a-f]{64}\Z")
PLAN_KEYS = frozenset({"version", "kind", "database_identity", "source", "code_version", "payload", "fingerprint"})
REVIEWED_PROFILE_PAYLOAD_KEYS = frozenset({
    "changes", "bindings", "observations", "identity_state", "counts", "coverage", "deferred",
    "field_conflicts", "lifecycle_pending", "source_identifier_collisions", "source_validation_issues",
})
SUPPLEMENT_PAYLOAD_KEYS = frozenset({
    "baseline", "changes", "identity_state", "profile_state", "profile_retention", "selected_contexts",
    "bindings", "observations", "binding_state", "expected_after_binding_state", "related_binding_state", "counts",
})
DEPARTMENT_PAYLOAD_KEYS = frozenset({"changes", "identity_state", "counts"})


class TeacherPlanContractError(ValueError):
    """An applied plan uses a producer/version/schema this reader cannot verify."""


@dataclass(frozen=True)
class TeacherPlanContract:
    name: str
    payload_keys: frozenset[str] | None
    requires_adoption_state: bool = False
    optional_payload_keys: frozenset[str] = frozenset()


PROFILE_V1 = TeacherPlanContract("teacher-profile-v1", None)
REVIEWED_PROFILE_V1 = TeacherPlanContract("teacher-profile-v1-reviewed", REVIEWED_PROFILE_PAYLOAD_KEYS)
SUPPLEMENT_V1 = TeacherPlanContract("teacher-identity-supplement-v1", SUPPLEMENT_PAYLOAD_KEYS)
DEPARTMENT_LEGACY_V1 = TeacherPlanContract("teacher-departments-v1-legacy", DEPARTMENT_PAYLOAD_KEYS)
DEPARTMENT_ADOPTION_V1 = TeacherPlanContract(
    "teacher-departments-v1-adoption-state", DEPARTMENT_PAYLOAD_KEYS | {"adoption_state"}, True,
)
FBC_PROFILE_V1 = TeacherPlanContract("teacher-profile-fbc-target-guards",
    REVIEWED_PROFILE_PAYLOAD_KEYS | {"source_identifier_state"},
    optional_payload_keys=frozenset({"review_target_binding_state", "review_legacy_seed_state"}))
CURRENT_PROFILE_V1 = TeacherPlanContract("teacher-profile-course-provenance",
    FBC_PROFILE_V1.payload_keys,
    optional_payload_keys=FBC_PROFILE_V1.optional_payload_keys | {"review_legacy_course_state"})
HISTORICAL_CONTRACTS = MappingProxyType({
    # The frozen ten-stage release used the profile and department commands.
    ("teachers", 1, TEACHER_RELEASE_R38): CURRENT_PROFILE_V1,
    ("teacher_departments", 1, TEACHER_RELEASE_R38): DEPARTMENT_ADOPTION_V1,
    # R7's completed cold chain verifies eight teacher and four department runs.
    # No supplement contract is inferred; original CV/role states stay intact.
    ("teachers", 1, TEACHER_RELEASE_ROLE_R7): CURRENT_PROFILE_V1,
    ("teacher_departments", 1, TEACHER_RELEASE_ROLE_R7): DEPARTMENT_ADOPTION_V1,
    # Actual two-person and five-person R6 teacher batches and repeats only.
    ("teachers", 1, TEACHER_RELEASE_BILINGUAL_R6): CURRENT_PROFILE_V1,
    # R5 actual single-target apply and both repeats verified only teachers.
    ("teachers", 1, TEACHER_RELEASE_R5): CURRENT_PROFILE_V1,
    # R4 actual cold-chain teacher and department plans/ledgers were verified.
    # No R4 supplement was executed: do not infer support for that kind.
    ("teachers", 1, TEACHER_RELEASE_R4): CURRENT_PROFILE_V1,
    ("teacher_departments", 1, TEACHER_RELEASE_R4): DEPARTMENT_ADOPTION_V1,
    # Exact sealed fbc readers only; applied receipts are never re-signed.
    ("teachers", 1, TEACHER_RELEASE_FBC): FBC_PROFILE_V1,
    ("teacher_identity_supplement", 1, TEACHER_RELEASE_FBC): SUPPLEMENT_V1,
    ("teacher_departments", 1, TEACHER_RELEASE_FBC): DEPARTMENT_ADOPTION_V1,
    ("teachers", 1, LEGACY_PROFILE_CODE): PROFILE_V1,
    ("teachers", 1, PROFILE_RELEASE_F914): PROFILE_V1,
    ("teachers", 1, PROFILE_RELEASE_D79): PROFILE_V1,
    # Verified finite D/C continuation: immutable source/ledger receipts use
    # the same profile v1 and complete department-adoption contracts. This
    # producer did not create the historical five-person supplement.
    ("teachers", 1, PROFILE_RELEASE_4A39): PROFILE_V1,
    ("teacher_identity_supplement", 1, PROFILE_RELEASE_F914): SUPPLEMENT_V1,
    ("teacher_identity_supplement", 1, PROFILE_RELEASE_D79): SUPPLEMENT_V1,
    ("teacher_departments", 1, PROFILE_RELEASE_F914): DEPARTMENT_LEGACY_V1,
    ("teacher_departments", 1, PROFILE_RELEASE_D79): DEPARTMENT_ADOPTION_V1,
    ("teacher_departments", 1, PROFILE_RELEASE_4A39): DEPARTMENT_ADOPTION_V1,
    # R6 initialization/release A/B/C receipts and R7 department continuations
    # verify all three kinds for these exact producers. Their profile payload
    # has eleven fixed keys; neither an arbitrary hash nor an altered schema is
    # authorized by registering these immutable applied plans.
    ("teachers", 1, TEACHER_RELEASE_R6_MAIN): REVIEWED_PROFILE_V1,
    ("teacher_identity_supplement", 1, TEACHER_RELEASE_R6_MAIN): SUPPLEMENT_V1,
    ("teacher_departments", 1, TEACHER_RELEASE_R6_MAIN): DEPARTMENT_ADOPTION_V1,
    ("teachers", 1, TEACHER_RELEASE_R6_CANDIDATE): REVIEWED_PROFILE_V1,
    ("teacher_identity_supplement", 1, TEACHER_RELEASE_R6_CANDIDATE): SUPPLEMENT_V1,
    ("teacher_departments", 1, TEACHER_RELEASE_R6_CANDIDATE): DEPARTMENT_ADOPTION_V1,
})
CURRENT_CONTRACTS = MappingProxyType({
    "teachers": CURRENT_PROFILE_V1,
    "teacher_identity_supplement": SUPPLEMENT_V1,
    "teacher_departments": DEPARTMENT_ADOPTION_V1,
})


def require_teacher_plan_contract(plan, kind, *, current_producer, declared_producers=None):
    """Return a known contract; package declarations can only narrow support.

    This validates the producer/version and outer payload schema only. Callers
    must still verify the immutable fingerprint, source chain, actual ledger,
    target identity and before/after values. A valid producer alone is never
    evidence that those checks succeeded.
    """
    if not isinstance(plan, dict) or set(plan) != PLAN_KEYS or plan.get("kind") != kind or kind not in CURRENT_CONTRACTS:
        raise TeacherPlanContractError("Unsupported historical teacher plan kind or envelope contract.")
    if type(plan.get("version")) is not int or plan["version"] != 1:
        raise TeacherPlanContractError("Unsupported historical teacher plan version; an exact integer version 1 is required.")
    producer = plan.get("code_version")
    if not isinstance(producer, str) or not SHA256.fullmatch(producer):
        raise TeacherPlanContractError("Unsupported historical teacher producer fingerprint.")
    if not isinstance(current_producer, str) or not SHA256.fullmatch(current_producer):
        raise TeacherPlanContractError("Installed teacher producer fingerprint is invalid.")
    contract = HISTORICAL_CONTRACTS.get((kind, plan["version"], producer))
    if contract is None and producer == current_producer:
        contract = CURRENT_CONTRACTS[kind]
    if contract is None:
        raise TeacherPlanContractError("Historical teacher code contract is unsupported; do not reseal the old plan.")
    if declared_producers is not None:
        if (not isinstance(declared_producers, (list, tuple, set, frozenset))
                or any(not isinstance(value, str) or not SHA256.fullmatch(value) for value in declared_producers)
                or producer not in declared_producers):
            raise TeacherPlanContractError("Historical teacher producer is outside the package's declared contract.")
    payload = plan.get("payload")
    if not isinstance(payload, dict):
        raise TeacherPlanContractError("Historical teacher plan payload requires an object.")
    if contract.payload_keys is not None and (not contract.payload_keys.issubset(payload)
            or set(payload) - contract.payload_keys - contract.optional_payload_keys):
        raise TeacherPlanContractError(f"Historical teacher payload differs from {contract.name}.")
    for key in contract.optional_payload_keys & payload.keys():
        expected = list if key == "review_target_binding_state" else dict
        if not isinstance(payload[key], expected) or not payload[key]:
            raise TeacherPlanContractError("Historical target-guard state has an invalid shape.")
        if key.startswith("review_legacy_") and payload.get("changes") != []:
            raise TeacherPlanContractError("Historical identity-only payload cannot contain Teacher changes.")
    if kind == "teachers" and not {"changes", "bindings", "observations", "identity_state", "counts"}.issubset(payload):
        raise TeacherPlanContractError("Historical profile payload lacks its existing write/ledger contract.")
    return contract
