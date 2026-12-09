from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Exists, OuterRef
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods, require_POST, require_safe

from .forms import ReturnClaimDecisionForm, ReturnClaimForm
from .models import Listing, ReturnClaim
from .services import decide_return_claim


def claimable_listing(pk, applicant):
    listing = get_object_or_404(Listing, pk=pk, kind=Listing.Kind.FOUND, status=Listing.Status.PUBLISHED)
    if listing.author_id == applicant.pk:
        raise PermissionDenied
    return listing


def submitted_claims_url():
    return reverse("claim-list", query={"tab": "sent"})


@login_required
@require_http_methods(["GET", "POST"])
@never_cache
def claim_create(request, pk):
    if request.method == "POST":
        return submit_claim(request, pk)
    listing = claimable_listing(pk, request.user)
    if listing.return_claims.filter(applicant=request.user).exists():
        return redirect(submitted_claims_url())
    return render(request, "board/claim_form.html", {"listing": listing, "form": ReturnClaimForm()})


@transaction.atomic
def submit_claim(request, pk):
    listing = claimable_listing(pk, request.user)
    if listing.return_claims.filter(applicant=request.user).exists():
        return redirect(submitted_claims_url())

    form = ReturnClaimForm(request.POST)
    if not form.is_valid():
        return render(request, "board/claim_form.html", {"listing": listing, "form": form}, status=400)
    claim = form.save(commit=False)
    claim.listing = listing
    claim.applicant = request.user
    claim.save()
    messages.success(request, "Заявка отправлена автору находки.")
    return redirect(submitted_claims_url())


@login_required
@require_safe
@never_cache
def claim_list(request):
    submitted = request.GET.get("tab") == "sent"
    claims = ReturnClaim.objects.select_related("listing", "listing__author", "applicant")
    if submitted:
        claims = claims.filter(applicant=request.user)
    else:
        active = ReturnClaim.objects.filter(listing_id=OuterRef("listing_id"), status=ReturnClaim.Status.ACCEPTED)
        claims = claims.filter(listing__author=request.user).annotate(has_accepted_claim=Exists(active))
    page = Paginator(claims, 10).get_page(request.GET.get("page"))
    return render(request, "board/claims.html", {"page_obj": page, "submitted": submitted})


@login_required
@require_POST
@never_cache
@transaction.atomic
def claim_decision(request, pk):
    claim = get_object_or_404(ReturnClaim.objects.select_related("listing"), pk=pk, listing__author=request.user)
    form = ReturnClaimDecisionForm(request.POST)
    if not form.is_valid():
        messages.error(request, "Проверьте действие и текст инструкции. Допустимо до 300 символов.")
        return redirect("claim-list")

    target = form.cleaned_data["target"]
    if decide_return_claim(claim, target, form.cleaned_data["handoff_note"]):
        messages.success(request, "Возврат отмечен." if target == ReturnClaim.Status.COMPLETED else "Решение сохранено.")
    else:
        messages.error(request, "Это действие сейчас недоступно.")
    return redirect("claim-list")
