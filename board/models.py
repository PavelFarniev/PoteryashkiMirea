from uuid import uuid4

from django.conf import settings
from django.contrib.auth.models import AbstractUser
from django.db import models


class User(AbstractUser):
    class Role(models.TextChoices):
        MEMBER = "member", "Пользователь"
        MODERATOR = "moderator", "Модератор"

    role = models.CharField("роль", max_length=12, choices=Role, default=Role.MEMBER)

    @property
    def can_moderate(self):
        return self.is_active and (self.is_superuser or self.role == self.Role.MODERATOR)

    @property
    def role_label(self):
        return "Администратор" if self.is_superuser else self.get_role_display()

    @property
    def display_name(self):
        return self.get_full_name() or self.username


def listing_photo_path(instance, filename):
    return f"listings/{uuid4().hex}.webp"


class Listing(models.Model):
    class Kind(models.TextChoices):
        LOST = "lost", "Потеряно"
        FOUND = "found", "Найдено"

    class Category(models.TextChoices):
        ELECTRONICS = "electronics", "Электроника"
        DOCUMENTS = "documents", "Документы"
        ACCESSORIES = "accessories", "Аксессуары"
        CLOTHING = "clothing", "Одежда"
        STUDY = "study", "Учёба"
        OTHER = "other", "Другое"

    class Campus(models.TextChoices):
        VERNADSKOGO_78 = "vernadskogo-78", "Вернадского, 78"
        VERNADSKOGO_86 = "vernadskogo-86", "Вернадского, 86"
        STROMYNKA = "stromynka", "Стромынка, 20"
        DMITROVSKOE = "dmitrovskoe", "Дмитровское шоссе, 33"
        OTHER = "other", "Другое место"

    class Status(models.TextChoices):
        PENDING = "pending", "На проверке"
        PUBLISHED = "published", "Опубликовано"
        REJECTED = "rejected", "Отклонено"
        HIDDEN = "hidden", "Скрыто"
        RETURNED = "returned", "Возвращено"

    PUBLIC_STATUSES = (Status.PUBLISHED, Status.RETURNED)
    MODERATOR_TRANSITIONS = {
        Status.PENDING: (Status.PUBLISHED, Status.REJECTED),
        Status.PUBLISHED: (Status.HIDDEN,),
        Status.RETURNED: (Status.HIDDEN,),
    }

    author = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="listings")
    kind = models.CharField("тип", max_length=5, choices=Kind)
    title = models.CharField("название", max_length=100)
    description = models.TextField("описание", max_length=1500)
    category = models.CharField("категория", max_length=15, choices=Category)
    campus = models.CharField("кампус", max_length=20, choices=Campus)
    location = models.CharField("точное место", max_length=120, blank=True)
    event_date = models.DateField("дата потери или находки")
    photo = models.ImageField("фотография", upload_to=listing_photo_path, blank=True)
    status = models.CharField("статус", max_length=10, choices=Status, default=Status.PENDING)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("-created_at", "-pk")
        indexes = [models.Index(fields=["status", "kind", "-created_at"], name="listing_catalog_idx")]
        verbose_name = "объявление"
        verbose_name_plural = "объявления"

    def __str__(self):
        return self.title

    @property
    def moderation_targets(self):
        if self.status == self.Status.HIDDEN:
            decision = self.moderation_actions.filter(to_status=self.Status.HIDDEN).first()
            if decision and decision.from_status in self.PUBLIC_STATUSES:
                return (decision.from_status,)
        return self.MODERATOR_TRANSITIONS.get(self.status, ())

    def can_view(self, user):
        return self.status in self.PUBLIC_STATUSES or (
            user.is_authenticated and (user.pk == self.author_id or user.can_moderate)
        )

    def can_edit(self, user):
        if not user.is_authenticated or user.pk != self.author_id or self.status not in (
            self.Status.PENDING, self.Status.PUBLISHED, self.Status.REJECTED,
        ):
            return False
        return self.kind != self.Kind.FOUND or not self.return_claims.filter(
            status=ReturnClaim.Status.ACCEPTED,
        ).exists()

    @property
    def accepts_return_claims(self):
        return self.kind == self.Kind.FOUND and self.status == self.Status.PUBLISHED


class Comment(models.Model):
    listing = models.ForeignKey(Listing, on_delete=models.CASCADE, related_name="comments")
    author = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="comments")
    body = models.TextField("текст", max_length=800)
    is_hidden = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("created_at", "pk")
        verbose_name = "комментарий"
        verbose_name_plural = "комментарии"


class Bookmark(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="bookmarks")
    listing = models.ForeignKey(Listing, on_delete=models.CASCADE, related_name="bookmarks")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=("user", "listing"), name="unique_user_listing_bookmark"),
        ]
        verbose_name = "закладка"
        verbose_name_plural = "закладки"


class ModerationAction(models.Model):
    listing = models.ForeignKey(Listing, on_delete=models.CASCADE, related_name="moderation_actions")
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True)
    from_status = models.CharField(max_length=10, choices=Listing.Status)
    to_status = models.CharField(max_length=10, choices=Listing.Status)
    note = models.CharField(max_length=300, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("-created_at", "-pk")
        verbose_name = "решение модератора"
        verbose_name_plural = "решения модераторов"


class ReturnClaim(models.Model):
    class Status(models.TextChoices):
        PENDING = "pending", "На рассмотрении"
        ACCEPTED = "accepted", "Принята"
        DECLINED = "declined", "Отклонена"
        COMPLETED = "completed", "Вещь передана"

    listing = models.ForeignKey(Listing, on_delete=models.CASCADE, related_name="return_claims")
    applicant = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="return_claims",
    )
    proof = models.TextField("Примета вещи", max_length=800)
    handoff_note = models.CharField("Как забрать вещь", max_length=300, blank=True)
    status = models.CharField(max_length=10, choices=Status, default=Status.PENDING)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("-created_at", "-pk")
        constraints = [
            models.UniqueConstraint(fields=("listing", "applicant"), name="unique_return_claim_applicant"),
            models.UniqueConstraint(
                fields=("listing",),
                condition=models.Q(status__in=("accepted", "completed")),
                name="unique_confirmed_return_claim",
            ),
        ]
        verbose_name = "заявка на возврат"
        verbose_name_plural = "заявки на возврат"
