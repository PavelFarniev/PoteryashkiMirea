from django.contrib import messages
from django.contrib.auth import login
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Exists, OuterRef
from django.http import FileResponse, Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods, require_POST, require_safe

from .forms import CommentForm, FilterForm, ListingForm, ModerationForm, SignUpForm
from .matching import MATCH_WINDOW_DAYS, find_matches
from .models import Bookmark, Comment, Listing
from .services import complete_listing, moderate, save_listing


def with_bookmarks(listings, user):
    if user.is_authenticated:
        return listings.annotate(
            is_bookmarked=Exists(Bookmark.objects.filter(user=user, listing_id=OuterRef("pk")))
        )
    return listings


def catalog(request):
    filters = FilterForm(request.GET)
    public = Listing.objects.filter(status__in=Listing.PUBLIC_STATUSES)
    listings = with_bookmarks(filters.apply(public), request.user)
    paginator = Paginator(listings, 9)
    return render(request, "board/catalog.html", {
        "page_obj": paginator.get_page(request.GET.get("page")),
        "filters": filters,
        "kind_tabs": [("", "Все"), *Listing.Kind.choices],
        "active_total": public.filter(status=Listing.Status.PUBLISHED).count(),
    })


def about(request):
    return render(request, "board/about.html")


def signup(request):
    if request.user.is_authenticated:
        return redirect("catalog")
    form = SignUpForm(request.POST if request.method == "POST" else None)
    if request.method == "POST" and form.is_valid():
        login(request, form.save())
        messages.success(request, "Аккаунт создан.")
        destination = request.POST.get("next", "")
        if url_has_allowed_host_and_scheme(destination, {request.get_host()}, request.is_secure()):
            return redirect(destination)
        return redirect("catalog")
    return render(request, "registration/signup.html", {
        "form": form, "next": request.GET.get("next", request.POST.get("next", "")),
    })


def get_visible_listing(request, pk):
    listing = get_object_or_404(
        with_bookmarks(Listing.objects.select_related("author"), request.user), pk=pk
    )
    if not listing.can_view(request.user):
        raise Http404
    return listing


def detail_page(request, listing, comment_form=None, status=200):
    own = request.user.is_authenticated and request.user.pk == listing.author_id
    has_claim = listing.accepts_return_claims and request.user.is_authenticated and not own and (
        listing.return_claims.filter(applicant=request.user).exists()
    )
    return render(request, "board/detail.html", {
        "listing": listing,
        "possible_matches": find_matches(listing, with_bookmarks(Listing.objects.all(), request.user)),
        "match_window_days": MATCH_WINDOW_DAYS,
        "comments": listing.comments.filter(is_hidden=False).select_related("author"),
        "comment_form": comment_form if comment_form is not None else CommentForm(),
        "can_edit": listing.can_edit(request.user),
        "is_listing_owner": own,
        "has_return_claim": has_claim,
        "can_complete": own and listing.status == Listing.Status.PUBLISHED,
        "can_bookmark": listing.status in Listing.PUBLIC_STATUSES,
        "decision": listing.moderation_actions.first() if listing.status == Listing.Status.REJECTED else None,
    }, status=status)


def listing_detail(request, pk):
    return detail_page(request, get_visible_listing(request, pk))



@require_safe
@never_cache
def listing_photo(request, pk):
    listing = get_visible_listing(request, pk)
    if not listing.photo:
        raise Http404
    try:
        photo = listing.photo.open("rb")
    except FileNotFoundError as error:
        raise Http404 from error
    return FileResponse(photo, content_type="image/webp")


@login_required
@require_http_methods(["GET", "POST"])
def listing_create(request):
    kind = request.GET.get("kind")
    initial = {"kind": kind} if kind in Listing.Kind.values else {}
    if request.method == "POST":
        form = ListingForm(request.POST, request.FILES)
        if form.is_valid():
            listing = save_listing(form, request.user)
            messages.success(request, "Объявление отправлено на проверку.")
            return redirect("listing-detail", pk=listing.pk)
    else:
        form = ListingForm(initial=initial)
    return render(request, "board/listing_form.html", {"form": form})


@login_required
@require_http_methods(["GET", "POST"])
@transaction.atomic
def listing_edit(request, pk):
    listing = get_object_or_404(Listing, pk=pk, author=request.user)
    if not listing.can_edit(request.user):
        raise PermissionDenied
    if request.method == "POST":
        form = ListingForm(request.POST, request.FILES, instance=listing)
        if form.is_valid():
            if form.has_changed():
                save_listing(form, request.user)
                messages.success(request, "Изменения отправлены на проверку.")
            return redirect("listing-detail", pk=listing.pk)
    else:
        form = ListingForm(instance=listing)
    return render(request, "board/listing_form.html", {"form": form, "listing": listing})


@login_required
@require_POST
@transaction.atomic
def listing_complete(request, pk):
    listing = get_object_or_404(Listing, pk=pk, author=request.user, status=Listing.Status.PUBLISHED)
    complete_listing(listing)
    messages.success(request, "Объявление отмечено как возвращённое.")
    return redirect("listing-detail", pk=pk)


@login_required
@require_POST
@transaction.atomic
def comment_create(request, pk):
    listing = get_visible_listing(request, pk)
    if listing.status != Listing.Status.PUBLISHED:
        raise PermissionDenied
    form = CommentForm(request.POST)
    if not form.is_valid():
        return detail_page(request, listing, form, status=400)
    comment = form.save(commit=False)
    comment.listing = listing
    comment.author = request.user
    comment.save()
    return redirect(reverse("listing-detail", args=[pk]) + "#comments")


@login_required
@require_POST
def comment_hide(request, pk):
    comment = get_object_or_404(Comment.objects.select_related("listing"), pk=pk)
    if not comment.listing.can_view(request.user):
        raise Http404
    if comment.author_id != request.user.pk and not request.user.can_moderate:
        raise PermissionDenied
    Comment.objects.filter(pk=pk).update(is_hidden=True)
    messages.success(request, "Комментарий скрыт.")
    return redirect(reverse("listing-detail", args=[comment.listing_id]) + "#comments")


@login_required
@require_POST
@transaction.atomic
def bookmark_change(request, pk):
    listing = get_visible_listing(request, pk)
    if listing.status not in Listing.PUBLIC_STATUSES:
        raise Http404
    if request.POST.get("action") == "remove":
        Bookmark.objects.filter(user=request.user, listing=listing).delete()
    elif request.POST.get("action") == "add":
        Bookmark.objects.get_or_create(user=request.user, listing=listing)
    else:
        raise PermissionDenied
    destination = request.POST.get("next", "")
    if url_has_allowed_host_and_scheme(destination, {request.get_host()}, request.is_secure()):
        return redirect(destination)
    return redirect("listing-detail", pk=pk)


@login_required
def dashboard(request):
    saved = request.GET.get("tab") == "saved"
    if saved:
        listings = Listing.objects.filter(
            bookmarks__user=request.user, status__in=Listing.PUBLIC_STATUSES
        ).order_by("-bookmarks__created_at", "-pk")
    else:
        listings = Listing.objects.filter(author=request.user)
    page = Paginator(with_bookmarks(listings, request.user), 9).get_page(request.GET.get("page"))
    return render(request, "board/dashboard.html", {"saved": saved, "page_obj": page})


@login_required
def moderation(request):
    if not request.user.can_moderate:
        raise PermissionDenied
    status = request.GET.get("status", Listing.Status.PENDING)
    if status not in Listing.Status.values:
        status = Listing.Status.PENDING
    return moderation_page(request, status)


def moderation_page(request, status, invalid_listing=None, form=None):
    listings = Listing.objects.filter(status=status).select_related("author")
    page_number = request.GET.get("page") or request.POST.get("page")
    page = Paginator(listings, 12).get_page(page_number)
    if invalid_listing is not None and invalid_listing not in page.object_list:
        page = Paginator([invalid_listing], 12).page(1)
    return render(request, "board/moderation.html", {
        "page_obj": page, "statuses": Listing.Status.choices, "status": status,
        "invalid_listing": invalid_listing, "moderation_form": form,
    }, status=400 if form else 200)


@login_required
@require_POST
@transaction.atomic
def moderation_change(request, pk):
    if not request.user.can_moderate:
        raise PermissionDenied
    listing = get_object_or_404(Listing, pk=pk)
    form = ModerationForm(request.POST)
    if not form.is_valid():
        return moderation_page(request, listing.status, listing, form)
    before = listing.status
    if not moderate(listing, request.user, form.cleaned_data["target"], form.cleaned_data["note"]):
        messages.error(request, "Этот переход сейчас недоступен.")
    else:
        messages.success(request, "Решение сохранено.")
    return redirect(reverse("moderation", query={"status": before}))
