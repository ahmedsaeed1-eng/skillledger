import json,subprocess,sys,unittest

GOOD="---\nname: doc-review\ndescription: Review documents.\n---\nReview headings.\n"

class CliTests(unittest.TestCase):
    def run_cli(self,args,data):
        return subprocess.run([sys.executable,"-m","skillledger",*args],input=data.encode(),capture_output=True)

    def test_review(self):
        r=self.run_cli(["review"],GOOD)
        self.assertEqual(r.returncode,0)
        self.assertTrue(json.loads(r.stdout)["valid"])
        self.assertEqual(self.run_cli(["review"],"not YAML").returncode,1)

    def test_inventory_and_compare(self):
        records=[{"text":GOOD},{"text":GOOD}]
        self.assertEqual(self.run_cli(["inventory"],json.dumps(records)).returncode,1)
        self.assertEqual(self.run_cli(["compare"],json.dumps({"before":records[0],"after":records[1]})).returncode,0)
        self.assertEqual(self.run_cli(["compare"],'{"before":1,"before":2,"after":3}').returncode,2)

    def test_bad_input(self):
        self.assertEqual(self.run_cli(["inventory"],"invalid JSON").returncode,2)
        self.assertEqual(self.run_cli(["inventory"],"{}").returncode,2)
