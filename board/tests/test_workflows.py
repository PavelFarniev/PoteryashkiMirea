from io import BytesIO
from tempfile import TemporaryDirectory

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from PIL import Image

from board.models import Bookmark, Comment, Listing, ModerationAction, User


class BoardTestCase(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.owner = User.objects.create_user("author", first_name="Автор")
        cls.reader = User.objects.create_user("reader")
        cls.moderator = User.objects.create_user("mod", role=User.Role.MODERATOR)
        cls.admin = User.objects.create_superuser("administrator")
        cls.data = {
            "kind": Listing.Kind.LOST, "title": "Синие наушники", "description": "Без чехла",
            "category": Listing.Category.ELECTRONICS, "campus": Listing.Campus.STROMYNKA,
            "location": "Стол у лифта", "event_date": timezone.localdate().isoformat(),
        }
        cls.public = Listing.objects.create(author=cls.owner, status=Listing.Status.PUBLISHED, **cls.data)
        cls.pending = Listing.objects.create(author=cls.owner, **(cls.data | {"title": "Черновик автора"}))

    def url(self, name, listing=None):
        return reverse(name, args=[(listing or self.public).pk])

    def update_status(self, listing, status, note=""):
        return self.client.post(self.url("moderation-change", listing), {"target": status, "note": note})

    def assert_listing_status(self, listing, status):
        listing.refresh_from_db()
        self.assertEqual(listing.status, status)


class CatalogTests(BoardTestCase):
    def test_guest_only_sees_public_catalog_and_detail(self):
        response = self.client.get(reverse("catalog"))
        self.assertContains(response, self.public.title)
        self.assertNotContains(response, self.pending.title)
        self.assertEqual(self.client.get(self.url("listing-detail", self.pending)).status_code, 404)

    def test_cyrillic_search_filters_by_words_and_multiple_fields(self):
        response = self.client.get(reverse("catalog"), {"q": "НАУШНИКИ ЛИФТА", "kind": "lost"})
        self.assertContains(response, self.public.title)
        response = self.client.get(reverse("catalog"), {"q": "НАУШНИКИ ЛИФТА", "campus": "other"})
        self.assertNotContains(response, self.public.title)

    def test_filtered_pagination_keeps_query(self):
        Listing.objects.bulk_create([
            Listing(author=self.owner, status=Listing.Status.PUBLISHED, **(self.data | {"title": f"Наушники {i}"}))
            for i in range(12)
        ])
        response = self.client.get(reverse("catalog"), {"q": "наушники", "kind": "lost", "sort": "old"})
        self.assertEqual(response.context["page_obj"].paginator.count, 13)
        self.assertEqual(response.context["page_obj"].object_list[0].pk, self.public.pk)
        self.assertContains(response, "page=2")
        self.assertContains(response, "kind=lost")

    def test_landing_and_account_templates_render(self):
        for name in ("about", "login", "signup"):
            with self.subTest(name=name):
                self.assertEqual(self.client.get(reverse(name)).status_code, 200)


class ListingTests(BoardTestCase):
    def test_guest_redirected_from_create(self):
        self.assertRedirects(
            self.client.get(reverse("listing-create")),
            reverse("login") + "?next=" + reverse("listing-create"),
        )

    def test_signup_ignores_role_and_external_redirect(self):
        password = "Mirea-test-password123*"
        response = self.client.post(reverse("signup"), {
            "first_name": "Анна", "username": "anna", "password1": password, "password2": password,
            "role": User.Role.MODERATOR, "is_superuser": True, "next": "https://example.org/",
        })
        self.assertRedirects(response, reverse("catalog"))
        user = User.objects.get(username="anna")
        self.assertEqual(user.role, User.Role.MEMBER)
        self.assertFalse(user.is_superuser)
        self.assertTrue(user.check_password(password))

    def test_create_waits_for_review_and_discards_supplied_owner(self):
        self.client.force_login(self.reader)
        response = self.client.post(reverse("listing-create"), self.data | {
            "title": "Ноутбук", "author": self.owner.pk, "status": Listing.Status.PUBLISHED,
        })
        listing = Listing.objects.get(title="Ноутбук")
        self.assertRedirects(response, self.url("listing-detail", listing))
        self.assertEqual(listing.author_id, self.reader.pk)
        self.assertEqual(listing.status, Listing.Status.PENDING)
        self.assertContains(self.client.get(reverse("dashboard")), "Ноутбук")
        self.client.logout()
        self.assertEqual(self.client.get(self.url("listing-detail", listing)).status_code, 404)

    def test_form_rejects_future_date_and_preserves_title(self):
        self.client.force_login(self.reader)
        response = self.client.post(reverse("listing-create"), self.data | {"event_date": "2099-01-01"})
        self.assertContains(response, "Выберите сегодняшнюю или более раннюю дату")
        self.assertContains(response, self.data["title"])
        self.assertEqual(Listing.objects.count(), 2)

    def test_only_owner_edits_and_actual_edit_resubmits(self):
        self.client.force_login(self.reader)
        self.assertEqual(self.client.post(self.url("listing-edit"), self.data).status_code, 404)
        self.client.force_login(self.owner)
        self.assertEqual(self.client.post(self.url("listing-edit"), self.data).status_code, 302)
        self.assert_listing_status(self.public, Listing.Status.PUBLISHED)
        self.assertEqual(self.client.post(self.url("listing-edit"), self.data | {"title": "Уточнённый цвет"}).status_code, 302)
        self.assert_listing_status(self.public, Listing.Status.PENDING)

    def test_returned_listing_is_visible_but_closed_for_comments(self):
        self.client.force_login(self.reader)
        self.assertEqual(self.client.post(self.url("listing-complete")).status_code, 404)
        self.client.force_login(self.owner)
        self.assertEqual(self.client.get(self.url("listing-complete")).status_code, 405)
        self.assertEqual(self.client.post(self.url("listing-complete")).status_code, 302)
        self.assert_listing_status(self.public, Listing.Status.RETURNED)
        self.assertEqual(self.client.post(self.url("comment-create"), {"body": "Поздний вопрос"}).status_code, 403)
        self.client.logout()
        self.assertContains(self.client.get(self.url("listing-detail")), "Возвращено")

    def test_photo_is_validated_and_visible_only_to_listing_viewers(self):
        image = BytesIO()
        Image.new("RGB", (32, 32), "gold").save(image, format="PNG")
        with TemporaryDirectory() as media, override_settings(MEDIA_ROOT=media):
            self.client.force_login(self.owner)
            upload = SimpleUploadedFile("image.png", image.getvalue(), "image/png")
            response = self.client.post(reverse("listing-create"), self.data | {"photo": upload})
            self.assertEqual(response.status_code, 302)
            listing = self.owner.listings.latest("pk")
            photo_url = self.url("listing-photo", listing)
            photo = self.client.get(photo_url)
            self.assertEqual(photo["Content-Type"], "image/webp")
            self.assertIn("no-store", photo["Cache-Control"])
            photo.close()
            self.client.force_login(self.reader)
            self.assertEqual(self.client.get(photo_url).status_code, 404)
            self.client.force_login(self.owner)
            with self.captureOnCommitCallbacks(execute=True):
                self.assertEqual(
                    self.client.post(self.url("listing-edit", listing), self.data | {"photo-clear": "on"}).status_code,
                    302,
                )
            self.assertEqual(self.client.get(photo_url).status_code, 404)
            self.assertFalse(listing.photo.storage.exists(listing.photo.name))

    def test_invalid_image_does_not_create_listing(self):
        self.client.force_login(self.owner)
        response = self.client.post(reverse("listing-create"), self.data | {
            "photo": SimpleUploadedFile("not-photo.png", b"plain text", "image/png"),
        })
        self.assertTrue(response.context["form"]["photo"].errors)
        self.assertEqual(Listing.objects.count(), 2)


class ModerationTests(BoardTestCase):
    def test_guest_and_regular_user_cannot_moderate(self):
        self.assertEqual(self.client.get(reverse("moderation")).status_code, 302)
        self.client.force_login(self.reader)
        self.assertEqual(self.client.get(reverse("moderation")).status_code, 403)
        self.assertEqual(self.update_status(self.pending, Listing.Status.PUBLISHED).status_code, 403)
        self.assert_listing_status(self.pending, Listing.Status.PENDING)

    def test_publication_creates_audit_entry_once(self):
        self.client.force_login(self.moderator)
        self.assertContains(self.client.get(reverse("moderation")), self.pending.title)
        self.assertEqual(self.update_status(self.pending, Listing.Status.PUBLISHED).status_code, 302)
        self.assertEqual(self.update_status(self.pending, Listing.Status.PUBLISHED).status_code, 302)
        self.assert_listing_status(self.pending, Listing.Status.PUBLISHED)
        action = ModerationAction.objects.get(listing=self.pending)
        self.assertEqual((action.actor_id, action.from_status, action.to_status), (
            self.moderator.pk, Listing.Status.PENDING, Listing.Status.PUBLISHED,
        ))

    def test_rejection_requires_reason_and_author_can_resubmit(self):
        self.client.force_login(self.moderator)
        response = self.update_status(self.pending, Listing.Status.REJECTED)
        self.assertContains(response, "Укажите причину отклонения", status_code=400)
        self.assert_listing_status(self.pending, Listing.Status.PENDING)
        self.update_status(self.pending, Listing.Status.REJECTED, "Уточните место.")
        self.client.force_login(self.owner)
        self.assertContains(self.client.get(self.url("listing-detail", self.pending)), "Уточните место.")
        self.client.post(self.url("listing-edit", self.pending), self.data | {"title": "Уточнил место"})
        self.assert_listing_status(self.pending, Listing.Status.PENDING)

    def test_hidden_returned_listing_restores_without_reopening(self):
        Listing.objects.filter(pk=self.public.pk).update(status=Listing.Status.RETURNED)
        self.client.force_login(self.moderator)
        self.update_status(self.public, Listing.Status.HIDDEN)
        self.assert_listing_status(self.public, Listing.Status.HIDDEN)
        self.update_status(self.public, Listing.Status.PUBLISHED)
        self.assert_listing_status(self.public, Listing.Status.HIDDEN)
        self.assertContains(self.client.get(reverse("moderation") + "?status=hidden"), "Восстановить")
        self.update_status(self.public, Listing.Status.RETURNED)
        self.assert_listing_status(self.public, Listing.Status.RETURNED)

    def test_admin_has_moderator_rights_and_can_change_role(self):
        self.client.force_login(self.moderator)
        self.assertEqual(self.client.get(reverse("admin:index")).status_code, 302)
        self.client.force_login(self.admin)
        self.assertEqual(self.client.get(reverse("admin:index")).status_code, 200)
        self.assertEqual(self.update_status(self.pending, Listing.Status.PUBLISHED).status_code, 302)
        response = self.client.post(reverse("admin:board_user_change", args=[self.reader.pk]), {
            "username": self.reader.username, "date_joined_0": "2026-01-01", "date_joined_1": "12:00:00",
            "is_active": "on", "role": User.Role.MODERATOR,
        })
        self.assertEqual(response.status_code, 302)
        self.reader.refresh_from_db()
        self.assertTrue(self.reader.can_moderate)


class InteractionTests(BoardTestCase):
    def test_comment_validation_and_moderator_hide(self):
        self.client.force_login(self.reader)
        response = self.client.post(self.url("comment-create"), {"body": "   "})
        self.assertEqual(response.status_code, 400)
        self.assertFalse(Comment.objects.exists())
        self.client.post(self.url("comment-create"), {"body": "Наушники на стойке"})
        comment = Comment.objects.get()
        self.assertEqual(comment.author, self.reader)
        hide_url = reverse("comment-hide", args=[comment.pk])
        self.client.force_login(self.owner)
        self.assertEqual(self.client.post(hide_url).status_code, 403)
        self.client.force_login(self.moderator)
        self.assertEqual(self.client.post(hide_url).status_code, 302)
        self.assertNotContains(self.client.get(self.url("listing-detail")), comment.body)

    def test_bookmark_is_unique_and_external_return_url_is_ignored(self):
        self.client.force_login(self.reader)
        url = self.url("bookmark-change")
        for _ in range(2):
            self.assertRedirects(self.client.post(url, {"action": "add", "next": "//example.org"}), self.url("listing-detail"))
        self.assertEqual(Bookmark.objects.count(), 1)
        self.assertContains(self.client.get(reverse("dashboard") + "?tab=saved"), self.public.title)
        self.client.post(url, {"action": "remove"})
        self.assertEqual(Bookmark.objects.count(), 0)

    def test_mutations_require_post_and_csrf(self):
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.owner)
        self.assertEqual(client.get(self.url("bookmark-change")).status_code, 405)
        self.assertEqual(client.post(self.url("bookmark-change"), {"action": "add"}).status_code, 403)
        self.assertEqual(client.post(self.url("comment-create"), {"body": "Вопрос"}).status_code, 403)
