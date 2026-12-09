from datetime import date, timedelta

from django.db import IntegrityError, transaction
from django.urls import reverse

from board.models import Listing, ReturnClaim

from .test_workflows import BoardTestCase


class MatchingTests(BoardTestCase):
    def create_listing(self, **fields):
        data = self.data | {
            "kind": Listing.Kind.FOUND, "title": "Подходящая находка", "status": Listing.Status.PUBLISHED,
        } | fields
        return Listing.objects.create(author=self.reader, **data)

    def test_matches_use_public_opposite_type_and_matching_campus_category_and_dates(self):
        with_window = date.fromisoformat(self.data["event_date"]) - timedelta(days=7)
        included = self.create_listing(event_date=with_window)
        self.create_listing(event_date=with_window - timedelta(days=1))
        other_loss = self.create_listing(kind=Listing.Kind.LOST)
        self.create_listing(category=Listing.Category.OTHER)
        self.create_listing(campus=Listing.Campus.OTHER)
        self.create_listing(title="Белая зарядка", description="Адаптер с витым проводом")
        for status in (Listing.Status.PENDING, Listing.Status.HIDDEN, Listing.Status.RETURNED):
            self.create_listing(status=status)

        response = self.client.get(self.url("listing-detail"))
        self.assertContains(response, "Возможные совпадения")
        self.assertEqual(response.context["possible_matches"], [included])
        reverse_match = self.client.get(self.url("listing-detail", included))
        self.assertEqual(reverse_match.context["possible_matches"], [other_loss, self.public])

    def test_words_rank_before_date_and_results_are_limited_to_three(self):
        best = self.create_listing(
            title="СИНИЕ НАУШНИКИ",
            event_date=date.fromisoformat(self.data["event_date"]) - timedelta(days=6),
        )
        for index in range(4):
            self.create_listing(title=f"Чёрный футляр {index}", description="Наушники могли остаться на стойке")
        response = self.client.get(self.url("listing-detail"))
        self.assertEqual(response.context["possible_matches"][0], best)
        self.assertEqual(len(response.context["possible_matches"]), 3)

    def test_pending_source_and_oldest_valid_date(self):
        self.client.force_login(self.owner)
        response = self.client.get(self.url("listing-detail", self.pending))
        self.assertNotContains(response, "Возможные совпадения")
        self.public.event_date = date.min
        self.public.save(update_fields=["event_date"])
        oldest = self.create_listing(event_date=date.min)
        self.assertEqual(self.client.get(self.url("listing-detail")).context["possible_matches"], [oldest])


class ReturnClaimTests(BoardTestCase):
    proof = "Фиолетовая наклейка на внутренней стороне."
    handoff = "Заберите у дежурного в корпусе."
    statuses = ReturnClaim.Status

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.found = Listing.objects.create(author=cls.owner, **(cls.data | {
            "kind": Listing.Kind.FOUND, "title": "Найденные наушники", "status": Listing.Status.PUBLISHED,
        }))
        cls.found_url = reverse("listing-detail", args=[cls.found.pk])
        cls.create_url = reverse("claim-create", args=[cls.found.pk])
        cls.incoming_url = reverse("claim-list")
        cls.sent_url = reverse("claim-list", query={"tab": "sent"})

    def claim(self, applicant=None, **fields):
        return ReturnClaim.objects.create(
            listing=self.found, applicant=applicant or self.reader,
            **({"proof": self.proof} | fields),
        )

    def decision(self, claim, target, **fields):
        return self.client.post(reverse("claim-decision", args=[claim.pk]), {"target": target, **fields})

    def assert_claim_status(self, claim, status):
        claim.refresh_from_db()
        self.assertEqual(claim.status, status)

    def test_only_logged_in_visitors_may_apply_to_published_found_items(self):
        self.assertContains(self.client.get(self.found_url), "Это моя вещь")
        self.assertEqual(self.client.get(self.create_url).status_code, 302)
        self.client.force_login(self.owner)
        self.assertEqual(self.client.post(self.create_url, {"proof": self.proof}).status_code, 403)
        self.client.force_login(self.reader)
        self.assertEqual(self.client.get(self.url("claim-create")).status_code, 404)
        self.found.status = Listing.Status.RETURNED
        self.found.save(update_fields=["status"])
        self.assertEqual(self.client.post(self.create_url, {"proof": self.proof}).status_code, 404)

    def test_form_validates_text_and_retry_does_not_duplicate_or_change_claim(self):
        self.client.force_login(self.reader)
        page = self.client.get(self.create_url)
        self.assertContains(page, "Примета видна только вам")
        self.assertIn("no-store", page["Cache-Control"])
        for proof in ("  ", "а" * 801):
            self.assertEqual(self.client.post(self.create_url, {"proof": proof}).status_code, 400)
        response = self.client.post(self.create_url, {
            "proof": self.proof, "applicant": self.owner.pk, "status": self.statuses.ACCEPTED,
        })
        self.assertRedirects(response, self.sent_url)
        self.assertRedirects(self.client.post(self.create_url, {"proof": "Другой текст"}), self.sent_url)
        claim = ReturnClaim.objects.get()
        self.assertEqual((claim.applicant, claim.status, claim.proof), (self.reader, self.statuses.PENDING, self.proof))
        self.assertContains(self.client.get(self.found_url), "Моя заявка")

    def test_only_participants_can_read_the_proof_and_handoff_instruction(self):
        claim = self.claim(status=self.statuses.ACCEPTED, handoff_note=self.handoff)
        for account in (None, self.moderator, self.admin):
            if account is not None:
                self.client.force_login(account)
                for endpoint in (self.incoming_url, self.sent_url):
                    response = self.client.get(endpoint)
                    self.assertNotContains(response, self.proof)
                    self.assertNotContains(response, self.handoff)
                self.assertEqual(self.decision(claim, self.statuses.DECLINED).status_code, 404)
            self.assertNotContains(self.client.get(self.found_url), self.proof)
        for account, endpoint in ((self.owner, self.incoming_url), (self.reader, self.sent_url)):
            self.client.force_login(account)
            response = self.client.get(endpoint)
            self.assertContains(response, self.proof)
            self.assertContains(response, self.handoff)
            self.assertIn("no-store", response["Cache-Control"])
        self.assertEqual(self.decision(claim, self.statuses.COMPLETED).status_code, 404)

    def test_owner_can_choose_only_one_claim_then_cancel_and_choose_another(self):
        first = self.claim()
        second = self.claim(self.moderator)
        self.client.force_login(self.owner)
        self.assertRedirects(self.decision(first, self.statuses.ACCEPTED, handoff_note=self.handoff), self.incoming_url)
        self.assert_claim_status(first, self.statuses.ACCEPTED)
        self.decision(second, self.statuses.ACCEPTED)
        self.assert_claim_status(second, self.statuses.PENDING)
        self.decision(first, self.statuses.DECLINED)
        self.assert_claim_status(first, self.statuses.DECLINED)
        self.assertEqual(first.handoff_note, "")
        self.decision(second, self.statuses.ACCEPTED)
        self.assert_claim_status(second, self.statuses.ACCEPTED)

    def test_completion_closes_listing_and_competing_claims(self):
        selected = self.claim()
        competing = self.claim(self.moderator)
        self.client.force_login(self.owner)
        self.decision(selected, self.statuses.COMPLETED)
        self.assert_claim_status(selected, self.statuses.PENDING)
        self.decision(selected, self.statuses.ACCEPTED, handoff_note=self.handoff)
        self.decision(selected, self.statuses.COMPLETED)
        self.assert_claim_status(selected, self.statuses.COMPLETED)
        self.assertEqual(selected.handoff_note, self.handoff)
        self.assert_claim_status(competing, self.statuses.DECLINED)
        self.assert_listing_status(self.found, Listing.Status.RETURNED)
        self.assertNotContains(self.client.get(self.found_url), "Это моя вещь")

    def test_completing_from_listing_has_same_effect_on_claims(self):
        accepted = self.claim(status=self.statuses.ACCEPTED)
        pending = self.claim(self.moderator)
        self.client.force_login(self.owner)
        self.assertRedirects(self.client.post(self.url("listing-complete", self.found)), self.found_url)
        self.assert_claim_status(accepted, self.statuses.COMPLETED)
        self.assert_claim_status(pending, self.statuses.DECLINED)

    def test_decision_ignores_hidden_listing_and_claimant_cannot_see_private_listing_changes(self):
        claim = self.claim()
        self.found.status = Listing.Status.HIDDEN
        self.found.title = "Текст скрытой версии"
        self.found.save(update_fields=["status", "title"])
        self.client.force_login(self.owner)
        self.decision(claim, self.statuses.ACCEPTED)
        self.assert_claim_status(claim, self.statuses.PENDING)
        self.client.force_login(self.reader)
        response = self.client.get(self.sent_url)
        self.assertContains(response, "Объявление сейчас недоступно")
        self.assertNotContains(response, self.found.title)

    def test_listing_type_cannot_change_after_first_claim_and_edits_pause_when_accepted(self):
        claim = self.claim()
        edit_url = self.url("listing-edit", self.found)
        self.client.force_login(self.owner)
        self.assertTrue(self.client.get(edit_url).context["form"]["kind"].field.disabled)
        response = self.client.post(edit_url, self.data | {"title": "Уточнённая находка"})
        self.assertRedirects(response, self.found_url)
        self.found.refresh_from_db()
        self.assertEqual(self.found.kind, Listing.Kind.FOUND)
        self.assertEqual(self.found.status, Listing.Status.PENDING)
        self.found.status = Listing.Status.PUBLISHED
        self.found.save(update_fields=["status"])
        self.decision(claim, self.statuses.ACCEPTED)
        self.assertEqual(self.client.post(edit_url, self.data).status_code, 403)

    def test_database_enforces_one_request_per_applicant_and_one_selected_claim(self):
        self.claim(status=self.statuses.ACCEPTED)
        with self.assertRaises(IntegrityError), transaction.atomic():
            self.claim()
        with self.assertRaises(IntegrityError), transaction.atomic():
            self.claim(self.moderator, status=self.statuses.COMPLETED)
