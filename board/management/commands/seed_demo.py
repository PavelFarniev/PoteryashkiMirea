from datetime import timedelta
from pathlib import Path
from secrets import token_urlsafe

from django.conf import settings
from django.core.files import File
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from board.models import Comment, Listing, User

DEMO_LISTINGS = (
    ("keys", "Ключи с чёрным брелоком", "found", "accessories", "vernadskogo-78",
     "Атриум, рядом с гардеробом", "Связка из трёх ключей на кольце. Один ключ с чёрной накладкой."),
    ("earbuds", "Беспроводные наушники", "lost", "electronics", "vernadskogo-86",
     "Аудитория 340", "Наушники в светлом футляре. Могли остаться на первой парте после пары."),
    ("cardholder", "Студенческий в зелёной обложке", "found", "documents", "stromynka",
     "У входа в библиотеку", "Тёмно-зелёная обложка для пропуска. В комментариях можно уточнить, где его забрать."),
    ("umbrella", "Складной чёрный зонт", "lost", "accessories", "vernadskogo-78",
     "Стойка у входа", "Чёрный зонт с короткой петлёй на ручке. Оставил его у входа."),
    ("bottle", "Голубая бутылка для воды", "found", "other", "dmitrovskoe",
     "Скамейка у спортзала", "Прозрачная бутылка с голубой крышкой и петлёй."),
    ("notebook", "Бордовый блокнот", "lost", "study", "vernadskogo-86",
     "Читальный зал", "Блокнот с резинкой и заметками по математике. Вещь нашлась в читальном зале."),
    (None, "Потерялись ключи с чёрным брелоком", "lost", "accessories", "vernadskogo-78",
     "Главный вход", "Три ключа на кольце с чёрным брелоком. Могли остаться у гардероба в атриуме."),
    (None, "Связка ключей у турникетов", "found", "accessories", "vernadskogo-78",
     "Полка у турникетов", "Ключи лежали на полке. На связке брелок с чёрным кольцом."),
)


class Command(BaseCommand):
    help = "Создаёт демонстрационные объявления, в том числе примеры для подбора совпадений."

    def add_arguments(self, parser):
        parser.add_argument(
            "--with-accounts", action="store_true",
            help="Создать демонстрационного модератора со случайным паролем (только при DEBUG).",
        )

    def handle(self, *args, **options):
        if options["with_accounts"] and not settings.DEBUG:
            raise CommandError("Демонстрационный вход доступен только при DJANGO_DEBUG=1.")
        output = []
        with transaction.atomic():
            author, _ = User.objects.get_or_create(
                username="mirea_demo_author", defaults={"first_name": "Бюро находок", "is_active": False},
            )
            if author.is_active:
                raise CommandError("Имя mirea_demo_author уже занято активным аккаунтом.")
            today = timezone.localdate()
            for index in reversed(range(len(DEMO_LISTINGS))):
                image, title, kind, category, campus, location, description = DEMO_LISTINGS[index]
                defaults = {
                    "kind": kind, "category": category, "campus": campus,
                    "location": location, "description": description, "event_date": today - timedelta(days=2 if image is None else index + 1),
                    "status": Listing.Status.RETURNED if image == "notebook" else Listing.Status.PUBLISHED,
                }
                listing, created = Listing.objects.get_or_create(author=author, title=title, defaults=defaults)
                if created and image:
                    photo_path = Path(settings.BASE_DIR) / "static" / "board" / "demo" / f"{image}.webp"
                    with photo_path.open("rb") as photo_file:
                        listing.photo.save(photo_path.name, File(photo_file), save=True)
            keys = Listing.objects.get(author=author, title=DEMO_LISTINGS[0][1])
            Comment.objects.get_or_create(
                listing=keys, author=author, body="Ключи передали на стойку у гардероба.",
            )
            if options["with_accounts"]:
                moderator, created = User.objects.get_or_create(
                    username="mirea_demo_mod", defaults={"role": User.Role.MODERATOR, "first_name": "Модератор"},
                )
                if created:
                    password = token_urlsafe(15)
                    moderator.set_password(password)
                    moderator.save(update_fields=["password"])
                    output.append(f"Локальный вход модератора: {moderator.username} / {password}")
                else:
                    output.append("Аккаунт mirea_demo_mod уже существует. Пароль не изменён.")
        self.stdout.write(self.style.SUCCESS("Демонстрационные объявления готовы."))
        for line in output:
            self.stdout.write(line)
