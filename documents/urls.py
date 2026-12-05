from django.urls import path

from . import views

urlpatterns = [
    path("belgeler/yeni/", views.document_create, name="document_create"),
    path("belgeler/gonderilenler/", views.document_sent, name="document_sent"),
    path("belgeler/takip/", views.document_tracking, name="document_tracking"),
    path("belgeler/tumu/", views.document_all, name="document_all"),
    path("belgeler/tumu/excel/", views.document_all_export, name="document_all_export"),
    path("belgeler/<int:pk>/", views.document_detail, name="document_detail"),
    path("belgeler/<int:pk>/indir/", views.document_download, name="document_download"),
    path("belgeler/<int:pk>/excel/", views.document_export_xlsx, name="document_export_xlsx"),
    path("belgeler/<int:pk>/yazdir/", views.document_print, name="document_print"),
    path(
        "belgeler/<int:pk>/versiyon/<int:number>/indir/",
        views.document_version_download,
        name="document_version_download",
    ),
    path("belgeler/<int:pk>/yeni-versiyon/", views.document_revise, name="document_revise"),
    path("belgeler/<int:pk>/imzala/", views.document_sign, name="document_sign"),
    path("belgeler/<int:pk>/gonder/", views.document_forward, name="document_forward"),
    path("belgeler/<int:pk>/iade/", views.document_return, name="document_return"),
    path("belgeler/<int:pk>/aktar/", views.document_reassign, name="document_reassign"),
    path("belgeler/<int:pk>/tamamla/", views.document_complete, name="document_complete"),
    path("bildirimler/okundu/", views.notification_read_all, name="notification_read_all"),
    path("bildirimler/<int:pk>/okundu/", views.notification_read, name="notification_read"),
]
