from django.db import transaction

from .models import Listing, ModerationAction, ReturnClaim


def save_listing(form, author):
    previous_name = form.initial.get("photo")
    listing = form.save(commit=False)
    listing.author = author
    listing.status = Listing.Status.PENDING
    listing.save()
    previous_name = getattr(previous_name, "name", None)
    if previous_name and previous_name != listing.photo.name:
        transaction.on_commit(lambda: listing.photo.storage.delete(previous_name))
    return listing


def moderate(listing, actor, target, note):
    if not actor.can_moderate or target not in listing.moderation_targets:
        return False
    previous_status = listing.status
    listing.status = target
    listing.save(update_fields=["status", "updated_at"])
    ModerationAction.objects.create(
        listing=listing, actor=actor, from_status=previous_status,
        to_status=target, note=note,
    )
    return True


def complete_listing(listing):
    listing.status = Listing.Status.RETURNED
    listing.save(update_fields=["status", "updated_at"])
    changed_at = listing.updated_at
    listing.return_claims.filter(status=ReturnClaim.Status.ACCEPTED).update(
        status=ReturnClaim.Status.COMPLETED, updated_at=changed_at,
    )
    listing.return_claims.filter(status=ReturnClaim.Status.PENDING).update(
        status=ReturnClaim.Status.DECLINED, updated_at=changed_at,
    )


def decide_return_claim(claim, target, handoff_note):
    if not claim.listing.accepts_return_claims:
        return False

    status = ReturnClaim.Status
    transitions = {
        status.PENDING: (status.ACCEPTED, status.DECLINED),
        status.ACCEPTED: (status.COMPLETED, status.DECLINED),
    }
    if target not in transitions.get(claim.status, ()):
        return False

    if target == status.ACCEPTED and claim.listing.return_claims.filter(status=status.ACCEPTED).exists():
        return False
    if target == status.COMPLETED:
        complete_listing(claim.listing)
    else:
        claim.status = target
        claim.handoff_note = handoff_note if target == status.ACCEPTED else ""
        claim.save(update_fields=["status", "handoff_note", "updated_at"])
    return True
