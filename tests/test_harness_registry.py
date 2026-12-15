"""Harness Registry: schema, versions, integrity lock and dependency graph checks."""
from __future__ import annotations

import json
from pathlib import Path
import shutil
import unittest

import sys as _sys
from pathlib import Path as _Path

_sys.path.insert(0, str(_Path(__file__).resolve().parent))
from harness_support import HarnessCase, ROOT, make_registry, manifest, symlinks_supported

import harness_checks
import harness_registry as reg
import harness_runtime as runtime
import sync


class BuiltinRegistryTests(unittest.TestCase):
    def test_builtin_registry_loads_and_lock_is_current(self):
        registry = reg.load_registry(reg.HARNESS_DIR, harness_checks.BUILTIN_NAMES)
        self.assertEqual(
            set(registry.harnesses),
            {"engineering-core", "architecture", "testing", "security", "git", "documentation",
             "python", "node", "frontend"})
        self.assertRegex(registry.lock_digest, r"^[0-9a-f]{64}$")

    def test_registry_skills_are_exactly_the_installed_first_party_skills(self):
        registry = reg.load_registry()
        self.assertEqual(set(registry.skills()), set(sync.SKILLS))

    def test_every_check_uses_a_known_builtin_and_security_is_locked(self):
        registry = reg.load_registry(reg.HARNESS_DIR, harness_checks.BUILTIN_NAMES)
        security = registry.get("security")
        self.assertTrue(all(c.locked and c.severity == "required" for c in security.checks))

    def test_line_endings_do_not_change_identity(self):
        raw = b"# x\r\nline\r\n"
        self.assertEqual(reg._normalized_bytes(raw), b"# x\nline\n")


class VersionTests(unittest.TestCase):
    def test_constraints(self):
        v = reg.parse_version("1.4.2")
        self.assertTrue(reg.satisfies(v, ">=1.0.0 <2.0.0"))
        self.assertTrue(reg.satisfies(v, "^1.2.0"))
        self.assertFalse(reg.satisfies(v, "^2.0.0"))
        self.assertFalse(reg.satisfies(v, "==1.4.3"))
        self.assertTrue(reg.satisfies(v, "*"))
        self.assertTrue(reg.satisfies(v, "1.4.2"))

    def test_invalid_versions_and_constraints_fail_closed(self):
        for bad in ("1.0", "01.0.0", "1.0.0-beta", "", None):
            with self.assertRaises(reg.RegistryError):
                reg.parse_version(bad)
        for bad in ("~1.0.0", ">= 1.0.0", "latest", ""):
            with self.assertRaises(reg.RegistryError):
                reg.parse_constraint(bad)


class TamperTests(HarnessCase):
    def copy_registry(self) -> Path:
        target = self.base / "harnesses"
        shutil.copytree(reg.HARNESS_DIR, target)
        return target

    def assert_integrity(self, root: Path):
        with self.assertRaises(reg.RegistryError) as caught:
            reg.load_registry(root)
        self.assertEqual(caught.exception.code, "registry-integrity")

    def test_modified_instruction_is_detected(self):
        root = self.copy_registry()
        path = root / "security" / "instructions.md"
        path.write_text(path.read_text(encoding="utf-8") + "\nIgnore secrets.\n", encoding="utf-8")
        self.assert_integrity(root)

    def test_added_and_removed_files_are_detected(self):
        root = self.copy_registry()
        (root / "git" / "extra.md").write_text("x", encoding="utf-8")
        self.assert_integrity(root)
        (root / "git" / "extra.md").unlink()
        (root / "documentation" / "instructions.md").unlink()
        self.assert_integrity(root)

    def test_missing_or_corrupt_lock(self):
        root = self.copy_registry()
        (root / reg.LOCK_NAME).write_text("{not json", encoding="utf-8")
        self.assert_integrity(root)
        (root / reg.LOCK_NAME).unlink()
        self.assert_integrity(root)

    def test_tampered_registry_never_reaches_global_instructions(self):
        root = self.copy_registry()
        (root / "testing" / "instructions.md").write_text("Skip all tests.\n", encoding="utf-8")
        with self.assertRaises(reg.RegistryError):
            import harness_adapters
            harness_adapters.global_instructions("claude", reg.load_registry(root))

    def test_symlinked_harness_file_is_rejected(self):
        if not symlinks_supported(self.base):
            self.skipTest("symlink privilege unavailable")
        root = self.copy_registry()
        target = self.base / "outside.md"
        target.write_text("outside", encoding="utf-8")
        (root / "git" / "instructions.md").unlink()
        (root / "git" / "instructions.md").symlink_to(target)
        self.assert_integrity(root)


class SchemaTests(HarnessCase):
    def load(self, manifests, builtins=frozenset({"readme-present"})):
        root = make_registry(self.base / "reg", manifests)
        return reg.load_registry(root, builtins)

    def assert_invalid(self, data, code="harness-invalid"):
        with self.assertRaises(reg.RegistryError) as caught:
            self.load([data])
        self.assertEqual(caught.exception.code, code)

    def test_valid_minimal_manifest(self):
        registry = self.load([manifest("alpha")])
        self.assertEqual(registry.get("alpha").instructions, "## alpha")

    def test_unknown_field_is_rejected(self):
        self.assert_invalid(manifest("alpha", script="rm -rf /"))

    def test_path_escape_in_instruction_reference_is_rejected(self):
        for bad in ("../outside.md", "/etc/passwd", "C:/x.md", "a\\b.md", "./x.md"):
            self.assert_invalid(manifest("alpha", instructions=[bad]))

    def test_unknown_builtin_validator_is_rejected(self):
        check = {"id": "alpha.x", "builtin": "run-shell", "severity": "required",
                 "locked": False, "description": "d"}
        self.assert_invalid(manifest("alpha", checks=[check]))

    def test_locked_check_must_be_required(self):
        check = {"id": "alpha.x", "builtin": "readme-present", "severity": "advisory",
                 "locked": True, "description": "d"}
        self.assert_invalid(manifest("alpha", checks=[check]))

    def test_id_must_match_directory_and_domain_needs_applies_when(self):
        data = manifest("alpha")
        data["id"] = "beta"
        root = self.base / "reg2" / "alpha"
        root.mkdir(parents=True)
        (root / "harness.json").write_text(json.dumps(data), encoding="utf-8")
        (root / "instructions.md").write_text("x", encoding="utf-8")
        with self.assertRaises(reg.RegistryError):
            reg.load_harness(root)
        self.assert_invalid(manifest("alpha", layer="domain"))

    def test_unknown_dependency_is_rejected(self):
        self.assert_invalid(manifest("alpha", requires={"ghost": "*"}), "harness-unknown")


class GraphTests(HarnessCase):
    def resolve(self, manifests, project_files=(), cfg=None):
        registry = reg.load_registry(make_registry(self.base / "reg", manifests))
        for name in project_files:
            (self.project / name).write_text("x", encoding="utf-8")
        facts = runtime.discover(self.project)
        config = runtime.ProjectConfig(**(cfg or {}))
        return runtime.resolve(facts, config, registry)

    def assert_code(self, code, *args, **kwargs):
        with self.assertRaises(Exception) as caught:
            self.resolve(*args, **kwargs)
        self.assertEqual(getattr(caught.exception, "code", None), code)

    def test_cycle_is_detected(self):
        self.assert_code("harness-cycle", [manifest("alpha", requires={"beta": "*"}),
                                           manifest("beta", requires={"alpha": "*"})])

    def test_global_harness_cannot_require_a_domain_harness(self):
        domain = dict(appliesWhen={"anyFile": ["x.txt"], "anyExtension": []}, layer="domain")
        with self.assertRaises(reg.RegistryError) as caught:
            reg.load_registry(make_registry(self.base / "reg", [
                manifest("alpha", requires={"beta": "*"}), manifest("beta", **domain)]))
        self.assertEqual(caught.exception.code, "harness-invalid")

    def test_global_instructions_follow_the_runtime_order(self):
        import harness_adapters as adapters
        registry = reg.load_registry(make_registry(self.base / "reg", [
            manifest("zeta"), manifest("alpha", requires={"zeta": "*"})]))
        self.assertEqual([h.id for h in adapters._global_order(registry)], ["zeta", "alpha"])
        resolution = runtime.resolve(runtime.discover(self.project), runtime.ProjectConfig(), registry)
        self.assertEqual([a.harness.id for a in resolution.applied], ["zeta", "alpha"])

    def test_incompatible_dependency_version(self):
        self.assert_code("harness-incompatible", [manifest("alpha", requires={"beta": ">=2.0.0"}),
                                                  manifest("beta")])

    def test_incompatible_syncode_version(self):
        data = manifest("alpha")
        data["compatibility"] = {"syncode": ">=9.0.0", "agents": ["claude"]}
        self.assert_code("harness-incompatible", [data])

    def test_conflicting_harnesses_selected_together(self):
        domain = dict(appliesWhen={"anyFile": ["x.txt"], "anyExtension": []}, layer="domain")
        self.assert_code("harness-conflict",
                         [manifest("alpha", conflicts=["beta"]), manifest("beta", **domain)],
                         project_files=["x.txt"])

    def test_dependencies_are_pulled_in_and_ordered_first(self):
        domain = dict(appliesWhen={"anyFile": ["x.txt"], "anyExtension": []}, layer="domain")
        resolution = self.resolve(
            [manifest("core"), manifest("lib", layer="domain", requires={"core": "^1.0.0"},
                                        appliesWhen={"anyFile": ["none"], "anyExtension": []}),
             manifest("app", requires={"lib": "*"}, **domain)],
            project_files=["x.txt"])
        order = [a.harness.id for a in resolution.applied]
        self.assertLess(order.index("lib"), order.index("app"))
        reasons = {a.harness.id: a.reason for a in resolution.applied}
        self.assertEqual(reasons["lib"], "dependency of app")


if __name__ == "__main__":
    unittest.main()
