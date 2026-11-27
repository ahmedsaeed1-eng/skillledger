import unittest
from pydantic import ValidationError
from skillledger.core import Submission,review,compare,inventory

GOOD="---\nname: release-checklist\ndescription: Prepare a release checklist.\nmetadata:\n  owner: engineering\n---\n# Checklist\nReview version.\n"

class ReviewTests(unittest.TestCase):
    def test_digest_and_schema(self):
        a=review(Submission(text=GOOD,source="team catalog",revision="v1"))
        b=review(Submission(text=GOOD.replace("\n","\r\n")))
        self.assertTrue(a["valid"])
        self.assertEqual(a["sha256"],b["sha256"])
        self.assertEqual(a["frontmatter"]["metadata"]["owner"],"engineering")
        self.assertFalse(a["provenance"]["verified"])

    def test_duplicate_invalid_yaml_and_unsafe_forms(self):
        for front in (
          "name: okay\nname: duplicate\ndescription: hi",
          "name: &a okay\ndescription: *a",
          "name: !!python/object/apply:os.system garbage\ndescription: hi",
          "name: okay\ndescription: [one,two]",
          "name: okay\ndescription: yes",
          "name: okay\ndescription: hi\nmetadata: {foo: {nested: {deep: x}}}",
          "name: okay\ndescription: hi\nmetadata: {foo: 12}"):
            with self.subTest(front=front):
                report=review(Submission(text="---\n"+front+"\n---\nText"))
                self.assertFalse(report["valid"])
                self.assertEqual(report["issues"][0]["code"],"frontmatter")

    def test_invalid_name_and_warning(self):
        report=review(Submission(text="---\nname: Bad_Name\ndescription: '  '\nextra: sample\n---\n"))
        self.assertFalse(report["valid"])
        self.assertEqual({i["code"] for i in report["issues"]},{"name","description","unknown_field","empty_body"})

    def test_multiline_description(self):
        result=review(Submission(text="---\nname: sample\ndescription: >-\n  Prepare\n  documentation.\n---\nbody"))
        self.assertTrue(result["valid"])
        self.assertEqual(result["description"],"Prepare documentation.")

    def test_compare(self):
        old=Submission(text=GOOD)
        new=Submission(text=GOOD.replace("Review version.","Review version.\nReview changelog.").replace("engineering","docs"))
        result=compare(old,new)
        self.assertTrue(result["body_changed"])
        self.assertTrue(result["review_required"])
        self.assertEqual(result["changed_body_lines"],{"added":1,"removed":0})
        self.assertEqual(result["changed_frontmatter"][0]["field"],"metadata")
        self.assertFalse(compare(old,old)["review_required"])

    def test_inventory_collisions(self):
        data=[Submission(text=GOOD),Submission(text=GOOD),Submission(text=GOOD+"Extra"),Submission(text=GOOD.replace("release-checklist","another"))]
        report=inventory(data)
        self.assertEqual(report["valid_count"],4)
        self.assertEqual(report["name_collisions"][0]["indices"],[0,1,2])
        self.assertEqual(report["name_collisions"][0]["distinct_content"],2)
        self.assertEqual(report["duplicate_content"][0]["indices"],[0,1])
        self.assertEqual(report,inventory(data))

    def test_body_not_echoed(self):
        report=review(Submission(text=GOOD+"Do not echo instruction body"))
        self.assertNotIn("Do not echo instruction body",str(report))

    def test_unicode_metadata_and_provenance_changes(self):
        for record in (
            {"text": GOOD, "source": "first\u2028second"},
            {"text": GOOD, "revision": "first\u0085second"},
            {"text": GOOD + "\ud800"},
            {"text": GOOD, "source": "\udfff"},
        ):
            with self.subTest(record=record), self.assertRaises(ValidationError):
                Submission(**record)
        old = Submission(text=GOOD, source="مستند")
        new = Submission(text=GOOD, source="other")
        result = compare(old, new)
        self.assertTrue(result["provenance_changed"])
        self.assertTrue(result["same_content"])
        self.assertFalse(result["review_required"])

    def test_trailing_newline_is_a_body_change(self):
        result = compare(Submission(text=GOOD), Submission(text=GOOD.rstrip("\n")))
        self.assertTrue(result["body_changed"])
        self.assertEqual(result["changed_body_lines"], {"added": 1, "removed": 1})
