from io import BytesIO

from django import forms
from django.contrib.auth.forms import UserCreationForm
from django.core.files.base import ContentFile
from django.db import models
from django.utils import timezone
from PIL import Image, ImageOps

from .models import Comment, Listing, ReturnClaim, User


class SignUpForm(UserCreationForm):
    first_name = forms.CharField(label="Имя", max_length=50)

    class Meta(UserCreationForm.Meta):
        model = User
        fields = ("first_name", "username")
        widgets = {"username": forms.TextInput(attrs={"autocomplete": "username", "autocapitalize": "none"})}


class UploadField(forms.ImageField):
    def to_python(self, data):
        if data and data.size > 5 * 1024 * 1024:
            raise forms.ValidationError("Выберите изображение размером до 5 МБ.")
        return super().to_python(data)


class ListingPhotoInput(forms.ClearableFileInput):
    template_name = "board/widgets/photo_input.html"


class ListingForm(forms.ModelForm):
    photo = UploadField(
        label="Фотография", required=False,
        help_text="JPG, PNG или WebP, до 5 МБ.",
        widget=ListingPhotoInput(attrs={"accept": "image/jpeg,image/png,image/webp"}),
    )

    class Meta:
        model = Listing
        fields = ("kind", "title", "description", "category", "campus", "location", "event_date", "photo")
        widgets = {
            "event_date": forms.DateInput(format="%Y-%m-%d", attrs={"type": "date"}),
            "description": forms.Textarea(attrs={"rows": 5, "placeholder": "Цвет, модель и другие приметы"}),
            "title": forms.TextInput(attrs={"placeholder": "Например, ключи с чёрным брелоком"}),
            "location": forms.TextInput(attrs={"placeholder": "Например, гардероб на первом этаже"}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance.pk and self.instance.kind == Listing.Kind.FOUND and self.instance.return_claims.exists():
            self.fields["kind"].disabled = True
            self.fields["kind"].help_text = "Тип закреплён после первой заявки на возврат."

    def clean_event_date(self):
        event_date = self.cleaned_data["event_date"]
        if event_date > timezone.localdate():
            raise forms.ValidationError("Выберите сегодняшнюю или более раннюю дату.")
        return event_date

    def clean_photo(self):
        photo = self.cleaned_data.get("photo")
        if "photo" not in self.files or not photo:
            return photo
        try:
            with Image.open(photo) as original:
                if original.format not in {"JPEG", "PNG", "WEBP"}:
                    raise forms.ValidationError("Поддерживаются только JPG, PNG и WebP.")
                if original.width * original.height > 25_000_000:
                    raise forms.ValidationError("Разрешение фотографии слишком большое.")
                image = ImageOps.exif_transpose(original)
                image.thumbnail((1600, 1600))
                buffer = BytesIO()
                image.convert("RGB").save(buffer, format="WEBP", quality=85)
        except (OSError, ValueError, Image.DecompressionBombError) as error:
            raise forms.ValidationError("Не удалось прочитать изображение.") from error
        return ContentFile(buffer.getvalue(), "photo.webp")


class CommentForm(forms.ModelForm):
    class Meta:
        model = Comment
        fields = ("body",)
        widgets = {"body": forms.Textarea(attrs={"rows": 3, "placeholder": "Уточните детали или сообщите, где видели вещь"})}


class FilterForm(forms.Form):
    q = forms.CharField(required=False, max_length=100)
    kind = forms.ChoiceField(required=False, choices=Listing.Kind.choices)
    category = forms.ChoiceField(required=False, choices=[("", "Все категории"), *Listing.Category.choices])
    campus = forms.ChoiceField(required=False, choices=[("", "Все кампусы"), *Listing.Campus.choices])
    status = forms.ChoiceField(required=False, choices=[
        ("", "Все статусы"), (Listing.Status.PUBLISHED, "Активные"), (Listing.Status.RETURNED, "Возвращено"),
    ])
    sort = forms.ChoiceField(required=False, choices=[("", "Сначала новые"), ("old", "Сначала старые")])

    def apply(self, listings):
        self.is_valid()
        filters = {
            field: self.cleaned_data[field]
            for field in ("category", "campus", "kind", "status")
            if self.cleaned_data.get(field)
        }
        listings = listings.filter(**filters)
        for term in self.cleaned_data.get("q", "").casefold().split():
            listings = listings.alias(
                folded_title=models.Func("title", function="CASEFOLD", output_field=models.TextField()),
                folded_description=models.Func("description", function="CASEFOLD", output_field=models.TextField()),
                folded_location=models.Func("location", function="CASEFOLD", output_field=models.TextField()),
            ).filter(
                models.Q(folded_title__contains=term)
                | models.Q(folded_description__contains=term)
                | models.Q(folded_location__contains=term)
            )
        if self.cleaned_data.get("sort") == "old":
            listings = listings.order_by("created_at", "pk")
        return listings


class ModerationForm(forms.Form):
    target = forms.ChoiceField(choices=Listing.Status.choices)
    note = forms.CharField(required=False, max_length=300)

    def clean(self):
        cleaned = super().clean()
        if cleaned.get("target") == Listing.Status.REJECTED and not cleaned.get("note"):
            self.add_error("note", "Укажите причину отклонения.")
        return cleaned


class ReturnClaimForm(forms.ModelForm):
    class Meta:
        model = ReturnClaim
        fields = ("proof",)
        widgets = {
            "proof": forms.Textarea(attrs={"rows": 5, "placeholder": "Например, какая надпись есть на обратной стороне?"}),
        }



class ReturnClaimDecisionForm(forms.Form):
    target = forms.ChoiceField(choices=(
        (ReturnClaim.Status.ACCEPTED, "Принять"),
        (ReturnClaim.Status.DECLINED, "Отклонить"),
        (ReturnClaim.Status.COMPLETED, "Подтвердить передачу"),
    ))
    handoff_note = forms.CharField(required=False, max_length=300)
