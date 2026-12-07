import pathlib
import unittest


BACKEND_ROOT = pathlib.Path(__file__).resolve().parents[3]
LOCAL_TEST_SCRIPTS = BACKEND_ROOT / "infrastructure/local-test/scripts"


class LocalTestFrontendCompanyConsistencyTest(unittest.TestCase):
    def test_release_scripts_require_dynamic_company_context_without_an_environment_uuid(self):
        build_script = (LOCAL_TEST_SCRIPTS / "build-local-release.sh").read_text(encoding="utf-8")
        switch_script = (LOCAL_TEST_SCRIPTS / "switch-local-release.sh").read_text(encoding="utf-8")

        self.assertIn('"companyContext": "dynamic"', build_script)
        self.assertIn('manifest.get("companyContext") != "dynamic"', switch_script)
        self.assertNotIn("verify-local-test-frontend-company.py", build_script)
        self.assertNotIn("VITE_WORKFLOW_COMPANY_ID", build_script)
        self.assertNotIn("VITE_WORKFLOW_COMPANY_ID", switch_script)

    def test_local_test_validation_does_not_require_a_preexisting_company(self):
        initializer = (LOCAL_TEST_SCRIPTS / "initialize-local-databases.sh").read_text(encoding="utf-8")
        database_inspector = (LOCAL_TEST_SCRIPTS / "inspect-local-test-database.php").read_text(encoding="utf-8")

        self.assertIn('company "$application_root/apps/company" empty', initializer)
        self.assertIn("CompanyService schema is initialized with no companies", database_inspector)
        self.assertNotIn("company ID is required", initializer)


if __name__ == "__main__":
    unittest.main()
