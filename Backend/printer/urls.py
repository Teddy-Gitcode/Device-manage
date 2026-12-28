"""
URL configuration for printer project.
"""
from django.contrib import admin
from django.urls import path, include
from django.conf import settings

from printer.views import dashboard
from devices.views import (
    login_view, logout_view, me_view, change_password_view,
    register_view, users_list_view, user_create_view, user_detail_view,
)

urlpatterns = [
    path("", dashboard, name="dashboard"),
    path("admin/", admin.site.urls),
    path("api/devices/", include("devices.urls")),
    path("api/auth/login/",    login_view,    name="api_login"),
    path("api/auth/logout/",   logout_view,   name="api_logout"),
    path("api/auth/register/", register_view, name="api_register"),
    path("api/auth/me/", me_view, name="api_me"),
    path("api/auth/change-password/", change_password_view, name="api_change_password"),
    path("api/auth/users/", users_list_view, name="api_users_list"),
    path("api/auth/users/create/", user_create_view, name="api_user_create"),
    path("api/auth/users/<int:user_id>/", user_detail_view, name="api_user_detail"),
]

if settings.DEBUG:
    from django.contrib.staticfiles.urls import staticfiles_urlpatterns
    urlpatterns += staticfiles_urlpatterns()
