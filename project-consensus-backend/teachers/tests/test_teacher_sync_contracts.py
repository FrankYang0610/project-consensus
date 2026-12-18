"""Explicit historical producer contracts, without Django or database access."""
from copy import deepcopy
import importlib.util
from pathlib import Path
import sys
import unittest

_SPEC = importlib.util.spec_from_file_location(
    "standalone_teacher_sync_contracts",
    Path(__file__).resolve().parents[1] / "services" / "teacher_sync_contracts.py",
)
_CONTRACTS = importlib.util.module_from_spec(_SPEC)
sys.modules[_SPEC.name] = _CONTRACTS
_SPEC.loader.exec_module(_CONTRACTS)


class TeacherSyncContractTests(unittest.TestCase):
    current = "e" * 64

    def plan(self, kind, producer, *, adoption=None):
        if kind == "teachers":
            payload = {"changes": [], "bindings": [], "observations": [], "identity_state": {}, "counts": {}}
            if producer in (_CONTRACTS.TEACHER_RELEASE_R6_MAIN, _CONTRACTS.TEACHER_RELEASE_R6_CANDIDATE):
                payload.update({key: [] for key in _CONTRACTS.REVIEWED_PROFILE_PAYLOAD_KEYS - payload.keys()})
            if producer in (self.current, _CONTRACTS.TEACHER_RELEASE_FBC, _CONTRACTS.TEACHER_RELEASE_R4,
                            _CONTRACTS.TEACHER_RELEASE_ROLE_R7, _CONTRACTS.TEACHER_RELEASE_R38):
                payload.update({key: [] for key in _CONTRACTS.FBC_PROFILE_V1.payload_keys - payload.keys()})
        elif kind == "teacher_identity_supplement":
            payload = {key: {} for key in _CONTRACTS.SUPPLEMENT_PAYLOAD_KEYS}
        else:
            payload = {key: {} for key in _CONTRACTS.DEPARTMENT_PAYLOAD_KEYS}
            if adoption is True or adoption is None and producer != _CONTRACTS.PROFILE_RELEASE_F914:
                payload["adoption_state"] = {"bindings": [], "observations": []}
        return {"version": 1, "kind": kind, "database_identity": "fixture-target", "source": {},
                "code_version": producer, "payload": payload, "fingerprint": "a" * 64}

    def require(self, plan, kind=None, **kwargs):
        return _CONTRACTS.require_teacher_plan_contract(plan, kind or plan["kind"], current_producer=self.current, **kwargs)

    def test_A_support_is_explicit_for_verified_and_installed_producers(self):
        for producer in (_CONTRACTS.LEGACY_PROFILE_CODE, _CONTRACTS.PROFILE_RELEASE_F914,
                         _CONTRACTS.PROFILE_RELEASE_D79, _CONTRACTS.PROFILE_RELEASE_4A39, self.current):
            plan = self.plan("teachers", producer)
            before = deepcopy(plan)
            self.assertEqual(self.require(plan).name, "teacher-profile-course-provenance" if producer == self.current else "teacher-profile-v1")
            self.assertEqual(plan, before)

    def test_R7_teacher_and_department_registration_does_not_authorize_supplement(self):
        for kind, expected in (("teachers", "teacher-profile-course-provenance"), ("teacher_departments", "teacher-departments-v1-adoption-state")):
            plan = self.plan(kind, _CONTRACTS.TEACHER_RELEASE_ROLE_R7); original = deepcopy(plan)
            self.assertEqual(self.require(plan).name, expected)
            self.assertEqual(plan, original)
            plan["payload"]["unreviewed_extension"] = {}
            with self.assertRaisesRegex(_CONTRACTS.TeacherPlanContractError, "payload differs"):
                self.require(plan)
        with self.assertRaisesRegex(_CONTRACTS.TeacherPlanContractError, "unsupported"):
            self.require(self.plan("teacher_identity_supplement", _CONTRACTS.TEACHER_RELEASE_ROLE_R7))

    def test_frozen_release_retains_only_the_two_actual_command_contracts(self):
        for kind in ("teachers", "teacher_departments"):
            plan = self.plan(kind, _CONTRACTS.TEACHER_RELEASE_R38)
            self.assertEqual(self.require(plan), _CONTRACTS.CURRENT_CONTRACTS[kind])
        with self.assertRaisesRegex(_CONTRACTS.TeacherPlanContractError, "unsupported"):
            self.require(self.plan("teacher_identity_supplement", _CONTRACTS.TEACHER_RELEASE_R38))

    def test_B_support_excludes_profile_only_legacy_producer(self):
        for producer in (_CONTRACTS.PROFILE_RELEASE_F914, _CONTRACTS.PROFILE_RELEASE_D79, self.current):
            self.assertEqual(self.require(self.plan("teacher_identity_supplement", producer)).name,
                             "teacher-identity-supplement-v1")
        with self.assertRaisesRegex(_CONTRACTS.TeacherPlanContractError, "unsupported"):
            self.require(self.plan("teacher_identity_supplement", _CONTRACTS.LEGACY_PROFILE_CODE))
        with self.assertRaisesRegex(_CONTRACTS.TeacherPlanContractError, "unsupported"):
            self.require(self.plan("teacher_identity_supplement", _CONTRACTS.PROFILE_RELEASE_4A39))

    def test_C_f914_three_key_contract_does_not_claim_modern_adoption_proof(self):
        legacy = self.require(self.plan("teacher_departments", _CONTRACTS.PROFILE_RELEASE_F914))
        self.assertFalse(legacy.requires_adoption_state)
        for producer in (_CONTRACTS.PROFILE_RELEASE_D79, _CONTRACTS.PROFILE_RELEASE_4A39, self.current):
            self.assertTrue(self.require(self.plan("teacher_departments", producer)).requires_adoption_state)
        with self.assertRaises(_CONTRACTS.TeacherPlanContractError):
            self.require(self.plan("teacher_departments", _CONTRACTS.LEGACY_PROFILE_CODE))

    def test_unknown_and_malformed_producers_cannot_be_authorized_by_a_package(self):
        for kind in _CONTRACTS.CURRENT_CONTRACTS:
            for producer in ("f" * 64, "not-sha", "A" * 64, True, None):
                with self.subTest(kind=kind, producer=producer), self.assertRaises(_CONTRACTS.TeacherPlanContractError):
                    self.require(self.plan(kind, producer), declared_producers=[producer])

    def test_bool_and_unregistered_versions_are_rejected_for_all_kinds(self):
        for kind in _CONTRACTS.CURRENT_CONTRACTS:
            for version in (True, False, 0, 2, "1", 1.0, None):
                plan = self.plan(kind, self.current);plan["version"] = version
                with self.subTest(kind=kind, version=version), self.assertRaises(_CONTRACTS.TeacherPlanContractError):
                    self.require(plan)

    def test_declared_profile_contract_only_narrows_known_support(self):
        plan = self.plan("teachers", _CONTRACTS.PROFILE_RELEASE_D79)
        self.require(plan, declared_producers=[_CONTRACTS.PROFILE_RELEASE_D79])
        with self.assertRaisesRegex(_CONTRACTS.TeacherPlanContractError, "declared contract"):
            self.require(plan, declared_producers=[_CONTRACTS.PROFILE_RELEASE_F914])
        unknown = self.plan("teachers", "f" * 64)
        with self.assertRaisesRegex(_CONTRACTS.TeacherPlanContractError, "unsupported"):
            self.require(unknown, declared_producers=["f" * 64])

    def test_C_contract_cannot_be_upgraded_or_downgraded_by_payload_shape(self):
        for producer, adoption in ((_CONTRACTS.PROFILE_RELEASE_F914, True),
                                   (_CONTRACTS.PROFILE_RELEASE_D79, False),
                                   (_CONTRACTS.PROFILE_RELEASE_4A39, False), (self.current, False)):
            with self.subTest(producer=producer, adoption=adoption), self.assertRaisesRegex(_CONTRACTS.TeacherPlanContractError, "payload differs"):
                self.require(self.plan("teacher_departments", producer, adoption=adoption))

    def test_unknown_payload_fields_and_kind_envelopes_do_not_bypass_contract(self):
        for kind in ("teacher_identity_supplement", "teacher_departments"):
            plan = self.plan(kind, self.current);plan["payload"]["future_semantics"] = True
            with self.subTest(kind=kind), self.assertRaises(_CONTRACTS.TeacherPlanContractError):
                self.require(plan)
        plan = self.plan("teachers", self.current)
        with self.assertRaises(_CONTRACTS.TeacherPlanContractError):
            self.require(plan, "teacher_departments")
        plan["unregistered_envelope"] = True
        with self.assertRaises(_CONTRACTS.TeacherPlanContractError):
            self.require(plan)

    def test_R6_applied_producers_support_only_their_verified_v1_schemas(self):
        expected = {
            "teachers": "teacher-profile-v1-reviewed",
            "teacher_identity_supplement": "teacher-identity-supplement-v1",
            "teacher_departments": "teacher-departments-v1-adoption-state",
        }
        for producer in (_CONTRACTS.TEACHER_RELEASE_R6_MAIN, _CONTRACTS.TEACHER_RELEASE_R6_CANDIDATE):
            for kind, name in expected.items():
                with self.subTest(producer=producer, kind=kind):
                    plan = self.plan(kind, producer)
                    before = deepcopy(plan)
                    contract = self.require(plan, declared_producers=[producer])
                    self.assertEqual(contract.name, name)
                    self.assertEqual(plan, before)
                    self.assertIsNotNone(contract.payload_keys)
                    for key in tuple(plan["payload"]):
                        missing = deepcopy(plan)
                        del missing["payload"][key]
                        with self.assertRaisesRegex(_CONTRACTS.TeacherPlanContractError, "payload differs"):
                            self.require(missing)
                    extra = deepcopy(plan)
                    extra["payload"]["future_semantics"] = True
                    with self.assertRaisesRegex(_CONTRACTS.TeacherPlanContractError, "payload differs"):
                        self.require(extra)

    def test_R6_registration_cannot_authorize_neighbor_hashes_versions_or_undeclared_producers(self):
        producers = (_CONTRACTS.TEACHER_RELEASE_R6_MAIN, _CONTRACTS.TEACHER_RELEASE_R6_CANDIDATE)
        for producer in producers:
            for kind in _CONTRACTS.CURRENT_CONTRACTS:
                with self.subTest(producer=producer, kind=kind):
                    plan = self.plan(kind, producer)
                    other = next(value for value in producers if value != producer)
                    with self.assertRaisesRegex(_CONTRACTS.TeacherPlanContractError, "declared contract"):
                        self.require(plan, declared_producers=[other])
                    versioned = deepcopy(plan)
                    versioned["version"] = 2
                    with self.assertRaisesRegex(_CONTRACTS.TeacherPlanContractError, "version"):
                        self.require(versioned)
                    unknown = deepcopy(plan)
                    unknown["code_version"] = producer[:-1] + ("0" if producer[-1] != "0" else "1")
                    with self.assertRaisesRegex(_CONTRACTS.TeacherPlanContractError, "unsupported"):
                        self.require(unknown, declared_producers=[unknown["code_version"]])
                    wrong_kind = deepcopy(plan)
                    wrong_kind["kind"] = "courses"
                    with self.assertRaisesRegex(_CONTRACTS.TeacherPlanContractError, "kind"):
                        self.require(wrong_kind)

    def test_R6_profile_and_department_payloads_cannot_be_swapped(self):
        for producer in (_CONTRACTS.TEACHER_RELEASE_R6_MAIN, _CONTRACTS.TEACHER_RELEASE_R6_CANDIDATE):
            profile = self.plan("teachers", producer)
            department = self.plan("teacher_departments", producer)
            for plan, payload in ((profile, department["payload"]), (department, profile["payload"])):
                swapped = deepcopy(plan)
                swapped["payload"] = deepcopy(payload)
                with self.subTest(producer=producer, kind=plan["kind"]), self.assertRaisesRegex(
                    _CONTRACTS.TeacherPlanContractError, "payload differs"
                ):
                    self.require(swapped)


    def test_R4_only_verified_teacher_and_department_schemas_are_readable(self):
        producer = _CONTRACTS.TEACHER_RELEASE_R4
        for kind in ("teachers", "teacher_departments"):
            plan = self.plan(kind, producer)
            if kind == "teachers":plan["payload"]["review_legacy_course_state"] = {"target": {"proof_digest": "a" * 64}}
            before = deepcopy(plan)
            self.require(plan, declared_producers=[producer]);self.assertEqual(plan, before)
            for key in tuple(plan["payload"]):
                if key.startswith("review_"):continue
                changed = deepcopy(plan);del changed["payload"][key]
                with self.assertRaises(_CONTRACTS.TeacherPlanContractError):self.require(changed)
            for change in (lambda p: p.update(code_version="f" * 64),
                           lambda p: p["payload"].update(unknown_semantics=True)):
                changed = deepcopy(plan);change(changed)
                with self.assertRaises(_CONTRACTS.TeacherPlanContractError):self.require(changed)
        with self.assertRaisesRegex(_CONTRACTS.TeacherPlanContractError, "unsupported"):
            self.require(self.plan("teacher_identity_supplement", producer))
        changed = self.plan("teachers", producer)
        changed["payload"].update(review_legacy_seed_state={"target": {}}, changes=[{"field": "title"}])
        with self.assertRaisesRegex(_CONTRACTS.TeacherPlanContractError, "identity-only"):
            self.require(changed)

    def test_fbc_applied_contracts_are_explicit_and_leave_receipts_unchanged(self):
        for kind in _CONTRACTS.CURRENT_CONTRACTS:
            plan = self.plan(kind, _CONTRACTS.TEACHER_RELEASE_FBC)
            before = deepcopy(plan)
            self.require(plan, declared_producers=[_CONTRACTS.TEACHER_RELEASE_FBC])
            self.assertEqual(plan, before)
            for key in tuple(plan["payload"]):
                changed = deepcopy(plan);del changed["payload"][key]
                with self.assertRaises(_CONTRACTS.TeacherPlanContractError):self.require(changed)
            plan["payload"]["unknown_semantics"] = {}
            with self.assertRaises(_CONTRACTS.TeacherPlanContractError):self.require(plan)

    def test_fbc_cannot_read_new_course_state_and_current_requires_identity_only_shape(self):
        plan = self.plan("teachers", _CONTRACTS.TEACHER_RELEASE_FBC)
        plan["payload"]["review_legacy_course_state"] = {"target": {"proof_digest": "a" * 64}}
        with self.assertRaises(_CONTRACTS.TeacherPlanContractError):self.require(plan)
        plan["code_version"] = self.current
        self.require(plan)
        plan["payload"]["changes"] = [{"unapproved": "Teacher write"}]
        with self.assertRaises(_CONTRACTS.TeacherPlanContractError):self.require(plan)
        plan["payload"]["changes"] = []
        for invalid in ([], {}, None, True):
            plan["payload"]["review_legacy_course_state"] = invalid
            with self.assertRaises(_CONTRACTS.TeacherPlanContractError):self.require(plan)

    def test_fbc_binding_and_seed_guards_are_independent_optional_keys(self):
        for states in ({}, {"review_target_binding_state": [{"target": "one"}]},
                       {"review_legacy_seed_state": {"one": {"projection": {}}}},
                       {"review_target_binding_state": [{"target": "one"}], "review_legacy_seed_state": {"one": {"projection": {}}}}):
            plan = self.plan("teachers", _CONTRACTS.TEACHER_RELEASE_FBC);plan["payload"].update(states)
            self.require(plan)
            with self.assertRaisesRegex(_CONTRACTS.TeacherPlanContractError, "declared contract"):
                self.require(plan, declared_producers=[self.current])


if __name__ == "__main__":
    unittest.main()
