from django.contrib.auth import views as auth_views
from django.urls import path

from . import claims, views

urlpatterns = [
    path("", views.catalog, name="catalog"),
    path("about/", views.about, name="about"),
    path("accounts/login/", auth_views.LoginView.as_view(redirect_authenticated_user=True), name="login"),
    path("accounts/logout/", auth_views.LogoutView.as_view(), name="logout"),
    path("accounts/signup/", views.signup, name="signup"),
    path("listings/new/", views.listing_create, name="listing-create"),
    path("listings/<int:pk>/", views.listing_detail, name="listing-detail"),
    path("listings/<int:pk>/photo/", views.listing_photo, name="listing-photo"),
    path("listings/<int:pk>/edit/", views.listing_edit, name="listing-edit"),
    path("listings/<int:pk>/complete/", views.listing_complete, name="listing-complete"),
    path("listings/<int:pk>/claim/", claims.claim_create, name="claim-create"),
    path("listings/<int:pk>/comment/", views.comment_create, name="comment-create"),
    path("listings/<int:pk>/bookmark/", views.bookmark_change, name="bookmark-change"),
    path("comments/<int:pk>/hide/", views.comment_hide, name="comment-hide"),
    path("my/", views.dashboard, name="dashboard"),
    path("my/claims/", claims.claim_list, name="claim-list"),
    path("my/claims/<int:pk>/decision/", claims.claim_decision, name="claim-decision"),
    path("moderation/", views.moderation, name="moderation"),
    path("moderation/<int:pk>/", views.moderation_change, name="moderation-change"),
]
