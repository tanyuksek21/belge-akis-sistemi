from django.urls import path

from . import views

urlpatterns = [
    path("", views.inbox, name="inbox"),
    path("panel/", views.dashboard, name="dashboard"),
]
