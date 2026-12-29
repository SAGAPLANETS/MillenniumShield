from django.urls import path

from . import views as v

urlpatterns = [
    path("lang/<str:code>/", v.set_lang, name="set_lang"),
    path("login/", v.signin),
    path("logout/", v.signout),
    path("api/v1/csrf", v.csrf_token),
    path("api/v1/status", v.status),
    path("api/v1/alerts", v.alerts),
    path("api/v1/collection/intent", v.intent),
    path("api/v1/research/jobs", v.jobs),
    path("", v.page),
    path("<slug:tab>/", v.page),
]
