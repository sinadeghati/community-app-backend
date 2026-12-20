from django.urls import path

from .audit_views import AdminAuditLogListView, AdminSettingsView
from .auth_views import AdminLoginView, AdminLogoutView, AdminMeView
from .csrf_views import AdminCsrfView
from .business_image_views import (
    AdminBusinessImageActionView,
    AdminBusinessImageDetailView,
    AdminBusinessImageEditView,
    AdminBusinessImageReorderView,
    AdminBusinessImageView,
)
from .business_views import (
    AdminBusinessActionView,
    AdminBusinessBulkStatusView,
    AdminBusinessDetailView,
    AdminBusinessGeocodeView,
    AdminBusinessListCreateView,
    AdminPremiumListingsView,
)
from .image_zip_views import (
    AdminBusinessImageZipApplyView,
    AdminBusinessImageZipView,
)
from .import_views import (
    AdminBusinessImportApplyView,
    AdminBusinessImportDetailView,
    AdminBusinessImportListCreateView,
    AdminBusinessImportRollbackView,
)
from .location_bulk_views import (
    AdminBusinessImportLocationApprovalView,
    AdminBusinessImportLocationCancelView,
    AdminBusinessImportLocationCandidatesView,
    AdminBusinessImportLocationFinishView,
    AdminBusinessImportLocationPreviewView,
)
from .location_views import (
    AdminBusinessLocationApprovalView,
    AdminBusinessLocationPreviewView,
)
from .claim_views import (
    AdminClaimApproveView,
    AdminClaimDetailView,
    AdminClaimListView,
    AdminClaimRejectView,
)
from .dashboard_views import DashboardStatsView
from .event_views import AdminEventActionView, AdminEventDetailView, AdminEventListCreateView
from .event_image_views import (
    AdminEventMediaDetailView,
    AdminEventMediaReorderView,
    AdminEventMediaView,
)
from .media_views import AdminEventCoverMediaView, AdminMediaActionView, AdminMediaListView
from .promotion_views import (
    AdminPromotionActionView,
    AdminPromotionDetailView,
    AdminPromotionListCreateView,
    AdminPromotionReorderView,
)
from .promotion_image_views import AdminPromotionHeroImageView
from .report_views import AdminReportActionView, AdminReportDetailView, AdminReportListView
from .review_views import AdminReviewActionView, AdminReviewDetailView, AdminReviewListView
from .user_views import (
    AdminUserBusinessesView,
    AdminUserClaimsView,
    AdminUserDetailView,
    AdminUserEventsView,
    AdminUserListView,
    AdminUserReportsView,
    AdminUserSuspendView,
    AdminUserUnsuspendView,
    AdminUserUnverifyEmailView,
    AdminUserVerifyEmailView,
)

urlpatterns = [
    path("auth/csrf/", AdminCsrfView.as_view(), name="admin-auth-csrf"),
    path("auth/login/", AdminLoginView.as_view(), name="admin-auth-login"),
    path("auth/logout/", AdminLogoutView.as_view(), name="admin-auth-logout"),
    path("auth/me/", AdminMeView.as_view(), name="admin-auth-me"),
    path("dashboard/stats/", DashboardStatsView.as_view(), name="admin-dashboard-stats"),
    path("users/", AdminUserListView.as_view(), name="admin-users-list"),
    path("users/<int:user_id>/", AdminUserDetailView.as_view(), name="admin-users-detail"),
    path("users/<int:user_id>/suspend/", AdminUserSuspendView.as_view(), name="admin-users-suspend"),
    path("users/<int:user_id>/unsuspend/", AdminUserUnsuspendView.as_view(), name="admin-users-unsuspend"),
    path("users/<int:user_id>/verify-email/", AdminUserVerifyEmailView.as_view(), name="admin-users-verify-email"),
    path("users/<int:user_id>/unverify-email/", AdminUserUnverifyEmailView.as_view(), name="admin-users-unverify-email"),
    path("users/<int:user_id>/businesses/", AdminUserBusinessesView.as_view(), name="admin-users-businesses"),
    path("users/<int:user_id>/events/", AdminUserEventsView.as_view(), name="admin-users-events"),
    path("users/<int:user_id>/claims/", AdminUserClaimsView.as_view(), name="admin-users-claims"),
    path("users/<int:user_id>/reports/", AdminUserReportsView.as_view(), name="admin-users-reports"),
    path("businesses/", AdminBusinessListCreateView.as_view(), name="admin-businesses-list"),
    path(
        "business-imports/",
        AdminBusinessImportListCreateView.as_view(),
        name="admin-business-imports",
    ),
    path(
        "business-imports/<int:batch_id>/apply/",
        AdminBusinessImportApplyView.as_view(),
        name="admin-business-import-apply",
    ),
    path(
        "business-imports/<int:batch_id>/rollback/",
        AdminBusinessImportRollbackView.as_view(),
        name="admin-business-import-rollback",
    ),
    path(
        "business-imports/<int:batch_id>/images/",
        AdminBusinessImageZipView.as_view(),
        name="admin-business-import-images",
    ),
    path(
        "business-imports/<int:batch_id>/images/<int:image_import_id>/apply/",
        AdminBusinessImageZipApplyView.as_view(),
        name="admin-business-import-images-apply",
    ),
    path(
        "business-imports/<int:batch_id>/location-candidates/",
        AdminBusinessImportLocationCandidatesView.as_view(),
        name="admin-business-import-location-candidates",
    ),
    path(
        "business-imports/<int:batch_id>/location-previews/",
        AdminBusinessImportLocationPreviewView.as_view(),
        name="admin-business-import-location-previews",
    ),
    path(
        "business-imports/<int:batch_id>/location-previews/cancel/",
        AdminBusinessImportLocationCancelView.as_view(),
        name="admin-business-import-location-previews-cancel",
    ),
    path(
        "business-imports/<int:batch_id>/location-previews/finish/",
        AdminBusinessImportLocationFinishView.as_view(),
        name="admin-business-import-location-previews-finish",
    ),
    path(
        "business-imports/<int:batch_id>/location-approvals/",
        AdminBusinessImportLocationApprovalView.as_view(),
        name="admin-business-import-location-approvals",
    ),
    path(
        "business-imports/<int:batch_id>/",
        AdminBusinessImportDetailView.as_view(),
        name="admin-business-import-detail",
    ),
    path(
        "businesses/bulk-status/",
        AdminBusinessBulkStatusView.as_view(),
        name="admin-businesses-bulk-status",
    ),
    path("businesses/geocode/", AdminBusinessGeocodeView.as_view(), name="admin-businesses-geocode"),
    path(
        "businesses/<int:business_id>/location-preview/",
        AdminBusinessLocationPreviewView.as_view(),
        name="admin-businesses-location-preview",
    ),
    path(
        "businesses/<int:business_id>/location-approval/",
        AdminBusinessLocationApprovalView.as_view(),
        name="admin-businesses-location-approval",
    ),
    path("businesses/<int:business_id>/", AdminBusinessDetailView.as_view(), name="admin-businesses-detail"),
    path("businesses/<int:business_id>/images/", AdminBusinessImageView.as_view(), name="admin-businesses-images"),
    path(
        "businesses/<int:business_id>/images/reorder/",
        AdminBusinessImageReorderView.as_view(),
        name="admin-businesses-images-reorder",
    ),
    path(
        "businesses/<int:business_id>/images/<int:image_id>/edit/",
        AdminBusinessImageEditView.as_view(),
        name="admin-businesses-images-edit",
    ),
    path(
        "businesses/<int:business_id>/images/<int:image_id>/",
        AdminBusinessImageDetailView.as_view(),
        name="admin-businesses-images-detail",
    ),
    path(
        "businesses/<int:business_id>/images/<int:image_id>/<str:action>/",
        AdminBusinessImageActionView.as_view(),
        name="admin-businesses-images-action",
    ),
    path(
        "businesses/<int:business_id>/<str:action>/",
        AdminBusinessActionView.as_view(),
        name="admin-businesses-action",
    ),
    path("premium-listings/", AdminPremiumListingsView.as_view(), name="admin-premium-listings"),
    path("events/", AdminEventListCreateView.as_view(), name="admin-events-list"),
    path("events/<int:event_id>/", AdminEventDetailView.as_view(), name="admin-events-detail"),
    path("events/<int:event_id>/media/", AdminEventMediaView.as_view(), name="admin-events-media"),
    path(
        "events/<int:event_id>/media/reorder/",
        AdminEventMediaReorderView.as_view(),
        name="admin-events-media-reorder",
    ),
    path(
        "events/<int:event_id>/media/<str:image_id>/",
        AdminEventMediaDetailView.as_view(),
        name="admin-events-media-detail",
    ),
    path(
        "events/<int:event_id>/<str:action>/",
        AdminEventActionView.as_view(),
        name="admin-events-action",
    ),
    path("promotions/", AdminPromotionListCreateView.as_view(), name="admin-promotions-list"),
    path(
        "promotions/reorder/",
        AdminPromotionReorderView.as_view(),
        name="admin-promotions-reorder",
    ),
    path("promotions/<int:promotion_id>/", AdminPromotionDetailView.as_view(), name="admin-promotions-detail"),
    path(
        "promotions/<int:promotion_id>/hero-image/",
        AdminPromotionHeroImageView.as_view(),
        name="admin-promotions-hero-image",
    ),
    path(
        "promotions/<int:promotion_id>/<str:action>/",
        AdminPromotionActionView.as_view(),
        name="admin-promotions-action",
    ),
    path("claims/", AdminClaimListView.as_view(), name="admin-claims-list"),
    path("claims/<int:claim_id>/", AdminClaimDetailView.as_view(), name="admin-claims-detail"),
    path("claims/<int:claim_id>/approve/", AdminClaimApproveView.as_view(), name="admin-claims-approve"),
    path("claims/<int:claim_id>/reject/", AdminClaimRejectView.as_view(), name="admin-claims-reject"),
    path("reviews/", AdminReviewListView.as_view(), name="admin-reviews-list"),
    path("reviews/<int:review_id>/", AdminReviewDetailView.as_view(), name="admin-reviews-detail"),
    path(
        "reviews/<int:review_id>/<str:action>/",
        AdminReviewActionView.as_view(),
        name="admin-reviews-action",
    ),
    path("reports/", AdminReportListView.as_view(), name="admin-reports-list"),
    path("reports/<int:report_id>/", AdminReportDetailView.as_view(), name="admin-reports-detail"),
    path(
        "reports/<int:report_id>/<str:action>/",
        AdminReportActionView.as_view(),
        name="admin-reports-action",
    ),
    path("media/", AdminMediaListView.as_view(), name="admin-media-list"),
    path("media/<int:media_id>/<str:action>/", AdminMediaActionView.as_view(), name="admin-media-action"),
    path(
        "event-media/<int:event_id>/<str:action>/",
        AdminEventCoverMediaView.as_view(),
        name="admin-event-media-action",
    ),
    path("audit-log/", AdminAuditLogListView.as_view(), name="admin-audit-log"),
    path("settings/", AdminSettingsView.as_view(), name="admin-settings"),
]
