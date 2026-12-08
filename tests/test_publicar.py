import json
import os
import shutil
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import publicar  # noqa: E402

REPO_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# The live file changes whenever a post is moved or published, so behaviour tests
# use a frozen copy (posts as they were before 2026-12-08). Only LivePostsShapeTest
# reads the live posts.json, and only for its shape.
LIVE_POSTS = os.path.join(REPO_DIR, "posts.json")
FIXTURE_POSTS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures", "posts.json")


def utc(*args):
    return datetime(*args, tzinfo=timezone.utc)


class FakeHttp:
    """Records every Composio call. Never touches the network."""

    def __init__(self, media=None, fail_on=None, accounts=None):
        self.calls = []
        self.gets = []
        # Response per lookup URL version; default: v3.1 returns the owner.
        self.accounts = accounts if accounts is not None else {"v3.1": (200, {"id": "ca_FJX4h3ETlwqv", "user_id": "owner-1"})}
        self.media = media or []
        self.fail_on = fail_on
        self.counter = 0

    def post_json(self, url, headers, body, timeout):
        slug = url.rsplit("/", 1)[-1]
        self.calls.append((slug, body))
        assert headers["x-api-key"] == "test-key"
        assert body["connected_account_id"] == publicar.CONNECTED_ACCOUNT_ID
        assert body["user_id"] == "owner-1"
        if slug == self.fail_on:
            return 400, json.dumps({"error": {"message": "boom"}})
        if slug == "INSTAGRAM_GET_IG_USER_MEDIA":
            data = {"data": self.media}
        elif slug == "INSTAGRAM_GET_IG_MEDIA":
            data = {"id": body["arguments"]["ig_media_id"], "permalink": "https://www.instagram.com/p/NEW/"}
        else:
            self.counter += 1
            data = {"id": "%s-%d" % (slug, self.counter)}
        return 200, json.dumps({"data": data, "error": None, "successful": True})

    def get_json(self, url, headers, timeout=30):
        assert headers["x-api-key"] == "test-key"
        assert url.endswith("/connected_accounts/" + publicar.CONNECTED_ACCOUNT_ID)
        self.gets.append(url)
        version = url.split("/api/")[1].split("/")[0]
        status, payload = self.accounts.get(version, (404, {"error": {"message": "not found"}}))
        return status, json.dumps(payload)

    def head(self, url, timeout=30):
        return 200, "image/jpeg"

    def slugs(self):
        return [c[0] for c in self.calls]


class DueSelectionTest(unittest.TestCase):
    def setUp(self):
        self.posts = publicar.load_posts(FIXTURE_POSTS)

    def test_nothing_due_one_minute_before_19h_sao_paulo(self):
        self.assertEqual(publicar.due_posts(self.posts, utc(2026, 12, 10, 21, 59)), [])

    def test_due_exactly_at_22h_utc(self):
        due = publicar.due_posts(self.posts, utc(2026, 12, 10, 22, 0))
        self.assertEqual([p["id"] for p in due], ["p5"])

    def test_same_instant_in_other_timezone(self):
        sp = datetime(2026, 12, 10, 19, 0, tzinfo=timezone(timedelta(hours=-3)))
        self.assertEqual([p["id"] for p in publicar.due_posts(self.posts, sp)], ["p5"])

    def test_oldest_first_and_skips_published(self):
        now = utc(2027, 1, 8, 0, 0)
        self.assertEqual([p["id"] for p in publicar.due_posts(self.posts, now)], ["p5", "p3", "p1"])
        self.posts[0]["status"] = "publicado"  # p5
        self.assertEqual([p["id"] for p in publicar.due_posts(self.posts, now)], ["p3", "p1"])

    def test_naive_now_rejected(self):
        with self.assertRaises(ValueError):
            publicar.due_posts(self.posts, datetime(2026, 12, 10, 22, 0))


class DuplicateCheckTest(unittest.TestCase):
    post = {"legenda": "Um brinde à pausa 🥂\n\nAs datas de fim de ano já esgotaram."}

    def test_first_line(self):
        self.assertEqual(publicar.first_line("\n  Olá 🌿  \nresto"), "Olá 🌿")
        self.assertEqual(publicar.first_line(None), "")

    def test_match_by_first_line_only(self):
        media = [
            {"id": "1", "caption": "Outro post\n\ntexto"},
            {"id": "2", "caption": "Um brinde à pausa 🥂\n\ntexto editado depois", "permalink": "L2"},
        ]
        self.assertEqual(publicar.find_existing(media, self.post)["id"], "2")

    def test_no_match(self):
        media = [{"id": "1", "caption": "Um brinde"}, {"id": "3"}]
        self.assertIsNone(publicar.find_existing(media, self.post))


class RunTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.posts_path = os.path.join(self.dir, "posts.json")
        shutil.copy(FIXTURE_POSTS, self.posts_path)
        with open(self.posts_path, "rb") as f:
            self.original = f.read()
        self.rm = mock.patch.object(publicar, "remove_images").start()
        self.addCleanup(mock.patch.stopall)
        self.addCleanup(shutil.rmtree, self.dir)

    def client(self, **kw):
        http = FakeHttp(**kw)
        return publicar.Composio("test-key", http=http), http

    def posts(self):
        return {p["id"]: p for p in publicar.load_posts(self.posts_path)}

    def test_dry_run_carousel_never_publishes_or_changes_repo(self):
        client, http = self.client()
        rc = publicar.run(client, self.posts_path, dry_run=True, post_id="p3", now=utc(2026, 12, 7))
        self.assertEqual(rc, 0)
        self.assertNotIn("INSTAGRAM_POST_IG_USER_MEDIA_PUBLISH", http.slugs())
        self.assertEqual(http.slugs().count("INSTAGRAM_POST_IG_USER_MEDIA"), 8)
        children = [b["arguments"] for s, b in http.calls if s == "INSTAGRAM_POST_IG_USER_MEDIA"]
        self.assertTrue(all(a["is_carousel_item"] and "caption" not in a for a in children))
        self.assertEqual([a["image_url"][-9:] for a in children],
                         ["p3/0%d.jpg" % n for n in range(1, 9)])
        carousel = [b["arguments"] for s, b in http.calls if s == "INSTAGRAM_CREATE_CAROUSEL_CONTAINER"][0]
        self.assertEqual(carousel["children"], ["INSTAGRAM_POST_IG_USER_MEDIA-%d" % n for n in range(1, 9)])
        self.assertEqual(carousel["caption"], self.posts()["p3"]["legenda"])
        with open(self.posts_path, "rb") as f:
            self.assertEqual(f.read(), self.original)
        self.rm.assert_not_called()

    def test_dry_run_without_id_tests_next_post(self):
        client, http = self.client()
        publicar.run(client, self.posts_path, dry_run=True, now=utc(2026, 12, 7))
        single = [b["arguments"] for s, b in http.calls if s == "INSTAGRAM_POST_IG_USER_MEDIA"]
        self.assertEqual(len(single), 1)
        self.assertTrue(single[0]["image_url"].endswith("/p5/01.jpg"))
        self.assertNotIn("INSTAGRAM_POST_IG_USER_MEDIA_PUBLISH", http.slugs())

    def test_real_run_before_date_does_nothing(self):
        client, http = self.client()
        publicar.run(client, self.posts_path, now=utc(2026, 12, 10, 21, 45))
        self.assertEqual(http.calls, [])

    def test_real_run_publishes_single_image(self):
        client, http = self.client()
        publicar.run(client, self.posts_path, now=utc(2026, 12, 10, 22, 0))
        self.assertEqual(http.slugs(), ["INSTAGRAM_GET_IG_USER_MEDIA", "INSTAGRAM_POST_IG_USER_MEDIA",
                                         "INSTAGRAM_POST_IG_USER_MEDIA_PUBLISH", "INSTAGRAM_GET_IG_MEDIA"])
        create = http.calls[1][1]["arguments"]
        self.assertEqual(create["caption"], self.posts()["p5"]["legenda"])
        self.assertEqual(http.calls[2][1]["arguments"]["creation_id"], "INSTAGRAM_POST_IG_USER_MEDIA-1")
        p5 = self.posts()["p5"]
        self.assertEqual(p5["status"], "publicado")
        self.assertEqual(p5["permalink"], "https://www.instagram.com/p/NEW/")
        self.assertTrue(p5["publicado_em"].endswith("-03:00"))
        self.rm.assert_called_once_with("p5", mock.ANY)
        self.assertEqual(self.posts()["p3"]["status"], "aprovado")  # one per run

    def test_already_on_instagram_is_marked_not_reposted(self):
        media = [{"id": "9", "caption": "Um brinde à pausa 🥂\n\nx", "permalink": "https://www.instagram.com/p/OLD/"}]
        client, http = self.client(media=media)
        publicar.run(client, self.posts_path, now=utc(2026, 12, 10, 22, 15))
        self.assertEqual(http.slugs(), ["INSTAGRAM_GET_IG_USER_MEDIA"])
        self.assertEqual(self.posts()["p5"]["permalink"], "https://www.instagram.com/p/OLD/")
        self.assertEqual(self.posts()["p5"]["status"], "publicado")
        self.rm.assert_called_once_with("p5", mock.ANY)

    def test_failed_child_container_stops_before_publish(self):
        client, http = self.client(fail_on="INSTAGRAM_CREATE_CAROUSEL_CONTAINER")
        with self.assertRaises(publicar.PublishError):
            publicar.run(client, self.posts_path, now=utc(2026, 12, 17, 22, 0), post_id="p3")
        self.assertNotIn("INSTAGRAM_POST_IG_USER_MEDIA_PUBLISH", http.slugs())
        with open(self.posts_path, "rb") as f:
            self.assertEqual(f.read(), self.original)

    def test_failed_publish_leaves_repo_unchanged(self):
        client, http = self.client(fail_on="INSTAGRAM_POST_IG_USER_MEDIA_PUBLISH")
        with self.assertRaises(publicar.PublishError):
            publicar.run(client, self.posts_path, now=utc(2026, 12, 10, 22, 0))
        self.assertEqual(http.slugs().count("INSTAGRAM_POST_IG_USER_MEDIA_PUBLISH"), 1)
        self.rm.assert_not_called()
        with open(self.posts_path, "rb") as f:
            self.assertEqual(f.read(), self.original)

    def test_real_run_refuses_future_post_id(self):
        client, http = self.client()
        with self.assertRaises(publicar.PublishError):
            publicar.run(client, self.posts_path, post_id="p4", now=utc(2026, 12, 10, 22, 0))
        self.assertEqual(http.calls, [])

    def test_missing_key(self):
        with self.assertRaises(publicar.PublishError):
            publicar.Composio("")


class UserIdLookupTest(unittest.TestCase):
    def test_lookup_once_and_sent_on_every_call(self):
        http = FakeHttp()
        client = publicar.Composio("test-key", http=http)
        client.execute("A", {})
        client.execute("B", {})
        self.assertEqual(len(http.gets), 1)
        self.assertTrue(http.gets[0].startswith("https://backend.composio.dev/api/v3.1/"))
        self.assertTrue(all(b["user_id"] == "owner-1" for _, b in http.calls))

    def test_falls_back_to_v3_when_v31_has_no_user_id(self):
        http = FakeHttp(accounts={"v3.1": (200, {"id": "ca"}), "v3": (200, {"user_id": "owner-1"})})
        client = publicar.Composio("test-key", http=http)
        self.assertEqual(client.user_id(), "owner-1")
        self.assertEqual(len(http.gets), 2)

    def test_missing_user_id_fails_before_any_tool_call(self):
        http = FakeHttp(accounts={"v3.1": (200, {"user_id": None}), "v3": (200, {"user_id": ""})})
        client = publicar.Composio("test-key", http=http)
        with self.assertRaisesRegex(publicar.PublishError, "user_id"):
            publicar.run(client, FIXTURE_POSTS, dry_run=True, post_id="p3", now=utc(2026, 12, 7))
        self.assertEqual(http.calls, [])

    def test_lookup_http_error_is_reported(self):
        http = FakeHttp(accounts={"v3.1": (401, {"error": {"message": "Invalid API key"}})})
        with self.assertRaisesRegex(publicar.PublishError, "Invalid API key"):
            publicar.Composio("test-key", http=http).user_id()


class ResponseParsingTest(unittest.TestCase):
    def test_find_id_nested(self):
        self.assertEqual(publicar.find_id({"response_data": {"id": "17"}}), "17")
        self.assertEqual(publicar.find_id({"id": 5}), "5")
        self.assertIsNone(publicar.find_id({"x": 1}))

    def test_find_media_list(self):
        self.assertEqual(publicar.find_media_list({"data": [{"id": "1"}], "paging": {}}), [{"id": "1"}])
        self.assertEqual(publicar.find_media_list({"data": {"data": []}}), [])

    def test_unsuccessful_response_raises(self):
        class H(FakeHttp):
            def post_json(self, url, headers, body, timeout):
                return 200, json.dumps({"data": {}, "error": "token expired", "successful": False})
        with self.assertRaisesRegex(publicar.PublishError, "token expired"):
            publicar.Composio("test-key", http=H()).execute("X", {})


class FirstPostPublishedTest(unittest.TestCase):
    """Regression: after the robot publishes a post and removes its folder, the rest still flows.

    On 2026-12-08 p5 was marked publicado and the suite broke because it read the live file.
    """

    def setUp(self):
        self.dir = tempfile.mkdtemp()  # repo dir with no image folders at all
        self.addCleanup(shutil.rmtree, self.dir)
        self.posts_path = os.path.join(self.dir, "posts.json")
        posts = publicar.load_posts(FIXTURE_POSTS)
        first = posts[0]
        self.assertEqual(first["id"], "p5")
        first["status"] = "publicado"
        first["permalink"] = "https://www.instagram.com/p/DONE/"
        first["publicado_em"] = "2026-12-08T18:54:16-03:00"
        publicar.save_posts(self.posts_path, posts)
        self.git = mock.patch.object(publicar.subprocess, "run").start()
        self.addCleanup(mock.patch.stopall)

    def posts(self):
        return {p["id"]: p for p in publicar.load_posts(self.posts_path)}

    def test_due_selection_skips_published_and_waits_for_next_date(self):
        posts = publicar.load_posts(self.posts_path)
        self.assertEqual(publicar.due_posts(posts, utc(2026, 12, 10, 22, 0)), [])
        self.assertEqual(publicar.due_posts(posts, utc(2026, 12, 17, 21, 59)), [])
        self.assertEqual([p["id"] for p in publicar.due_posts(posts, utc(2026, 12, 17, 22, 0))], ["p3"])
        self.assertEqual(publicar.next_pending(posts)["id"], "p3")

    def test_real_run_before_next_date_does_nothing(self):
        http = FakeHttp()
        client = publicar.Composio("test-key", http=http)
        with open(self.posts_path, "rb") as f:
            before = f.read()
        self.assertEqual(publicar.run(client, self.posts_path, now=utc(2026, 12, 17, 21, 45), repo_dir=self.dir), 0)
        self.assertEqual(http.calls, [])
        with open(self.posts_path, "rb") as f:
            self.assertEqual(f.read(), before)

    def test_real_run_on_next_date_publishes_next_post(self):
        http = FakeHttp()
        client = publicar.Composio("test-key", http=http)
        publicar.run(client, self.posts_path, now=utc(2026, 12, 17, 22, 0), repo_dir=self.dir)
        self.assertEqual(http.slugs().count("INSTAGRAM_POST_IG_USER_MEDIA"), 8)
        self.assertEqual(http.slugs()[-2:], ["INSTAGRAM_POST_IG_USER_MEDIA_PUBLISH", "INSTAGRAM_GET_IG_MEDIA"])
        posts = self.posts()
        self.assertEqual(posts["p3"]["status"], "publicado")
        self.assertEqual(posts["p5"]["permalink"], "https://www.instagram.com/p/DONE/")
        self.assertEqual(posts["p1"]["status"], "aprovado")
        self.git.assert_not_called()  # no p3 folder in this repo dir, so nothing to git rm


class LivePostsShapeTest(unittest.TestCase):
    """Light check of the live posts.json: shape only, never dates relative to a fixed day."""

    def setUp(self):
        self.posts = publicar.load_posts(LIVE_POSTS)

    def test_ids_unique(self):
        ids = [p["id"] for p in self.posts]
        self.assertEqual(len(ids), len(set(ids)))

    def test_pending_posts_are_complete(self):
        for p in self.posts:
            if p.get("status") == publicar.PUBLISHED:
                continue
            with self.subTest(post=p["id"]):
                when = publicar.parse_when(p["quando"])  # raises without an offset
                self.assertIsNotNone(when.utcoffset())
                self.assertTrue(p.get("legenda", "").strip())
                self.assertTrue(p.get("titulo", "").strip())
                slides = int(p["slides"])
                self.assertGreaterEqual(slides, 1)
                for n in range(1, slides + 1):
                    path = os.path.join(REPO_DIR, p["id"], "%02d.jpg" % n)
                    self.assertTrue(os.path.isfile(path), "falta a imagem %s" % path)


if __name__ == "__main__":
    unittest.main()
