from django.urls import path

from . import views

urlpatterns = [
    path("birimler/", views.unit_list, name="unit_list"),
    path("birimler/yeni/", views.unit_create, name="unit_create"),
    path("birimler/<int:pk>/duzenle/", views.unit_update, name="unit_update"),
    path("birimler/<int:pk>/sil/", views.unit_delete, name="unit_delete"),
    path("birimler/<int:pk>/sifre/", views.unit_set_password, name="unit_set_password"),
    path("sifre/", views.UnitPasswordChangeView.as_view(), name="password_change"),
]
