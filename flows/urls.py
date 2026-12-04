from django.urls import path

from . import views

urlpatterns = [
    path("akislar/", views.flow_list, name="flow_list"),
    path("akislar/yeni/", views.flow_create, name="flow_create"),
    path("akislar/<int:pk>/duzenle/", views.flow_update, name="flow_update"),
    path("akislar/<int:pk>/gecisler/", views.flow_transitions, name="flow_transitions"),
    path("akislar/<int:pk>/sil/", views.flow_delete, name="flow_delete"),
]
