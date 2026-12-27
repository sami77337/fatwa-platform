from django.urls import path

from . import views, written_archive

urlpatterns = [
    path("casework/operations/written-archive/", written_archive.workspace, name="operational_written_archive"),
    path("casework/operations/", views.workspace, name="operational_workspace"),
    path("casework/operations/login/", views.login, name="operational_login"),
    path("casework/operations/logout/", views.logout, name="operational_logout"),
]
