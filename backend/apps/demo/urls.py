from django.urls import path

from . import views

urlpatterns = [path("notes", views.NoteListView.as_view(), name="demo-note-list")]
