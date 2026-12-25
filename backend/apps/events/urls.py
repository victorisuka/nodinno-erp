from django.urls import path

from . import views

urlpatterns = [
    path("spaces", views.SpaceListView.as_view(), name="events-space-list"),
    path("spaces/<uuid:pk>", views.SpaceView.as_view(), name="events-space"),
    path("spaces/<uuid:pk>/status", views.SpaceStatusView.as_view(), name="events-space-status"),
    path("spaces/<uuid:pk>/plan", views.SpacePlanView.as_view(), name="events-space-plan"),
    path("spaces/<uuid:pk>/photos", views.SpacePhotosView.as_view(), name="events-space-photos"),
    path("photos/<uuid:pk>", views.SpacePhotoView.as_view(), name="events-photo"),
    path("resources", views.ResourceListView.as_view(), name="events-resource-list"),
    path("resources/<uuid:pk>", views.ResourceView.as_view(), name="events-resource"),
    path("calendar", views.CalendarView.as_view(), name="events-calendar"),
    path("availability", views.AvailabilityView.as_view(), name="events-availability"),
    path("options", views.OptionsView.as_view(), name="events-options"),
    path("blocks", views.BlockListView.as_view(), name="events-block-list"),
    path("blocks/<uuid:pk>", views.BlockView.as_view(), name="events-block"),
    path("bookings", views.BookingListView.as_view(), name="events-booking-list"),
    path("bookings/<uuid:pk>", views.BookingView.as_view(), name="events-booking"),
    path(
        "bookings/<uuid:pk>/option", views.BookingOptionView.as_view(), name="events-booking-option"
    ),
    path("bookings/<uuid:pk>/lose", views.BookingLoseView.as_view(), name="events-booking-lose"),
    path(
        "bookings/<uuid:pk>/reopen", views.BookingReopenView.as_view(), name="events-booking-reopen"
    ),
    path("bookings/<uuid:pk>/slots", views.BookingSlotsView.as_view(), name="events-booking-slots"),
    path(
        "bookings/<uuid:pk>/slots/<uuid:slot_id>",
        views.BookingSlotView.as_view(),
        name="events-booking-slot",
    ),
]
