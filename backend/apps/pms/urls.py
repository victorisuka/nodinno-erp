from django.urls import path

from . import views

urlpatterns = [
    path("amenities", views.AmenityListView.as_view(), name="pms-amenity-list"),
    path("room-types", views.RoomTypeListView.as_view(), name="pms-room-type-list"),
    path("room-types/<uuid:pk>", views.RoomTypeDetailView.as_view(), name="pms-room-type"),
    path(
        "room-types/<uuid:pk>/archive",
        views.ArchiveRoomTypeView.as_view(),
        name="pms-room-type-archive",
    ),
    path(
        "room-types/<uuid:pk>/reactivate",
        views.ReactivateRoomTypeView.as_view(),
        name="pms-room-type-reactivate",
    ),
    path("rooms", views.RoomListView.as_view(), name="pms-room-list"),
    path("rooms/<uuid:pk>", views.RoomDetailView.as_view(), name="pms-room"),
    path("rooms/<uuid:pk>/archive", views.ArchiveRoomView.as_view(), name="pms-room-archive"),
    path(
        "rooms/<uuid:pk>/reactivate", views.ReactivateRoomView.as_view(), name="pms-room-reactivate"
    ),
    path(
        "rooms/<uuid:pk>/change-type",
        views.ChangeRoomTypeView.as_view(),
        name="pms-room-change-type",
    ),
    path("rooms/<uuid:pk>/connect", views.ConnectRoomView.as_view(), name="pms-room-connect"),
    path(
        "rooms/<uuid:pk>/disconnect", views.DisconnectRoomView.as_view(), name="pms-room-disconnect"
    ),
    path("rooms/<uuid:pk>/blocks", views.BlockRoomView.as_view(), name="pms-room-block"),
    path("blocks/<uuid:pk>/release", views.ReleaseBlockView.as_view(), name="pms-block-release"),
]
