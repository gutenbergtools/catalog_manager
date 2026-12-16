from django.conf import settings
from django.contrib import admin
from django.contrib.auth import views as auth
from django.http import HttpResponse
from django.urls import path, reverse_lazy
from django_ratelimit.decorators import ratelimit

from . import views
from .jobs import views as job_views
from .proxy import client_ip

throttle_login = ratelimit(key="ip", rate=settings.RATE_LOGIN, method="POST", block=True)
# Scope the second bucket to (client, username): blocking a bare username would
# let one attacker lock a known account out, and a non-blocking counter is
# useless. Rotating IPs still hit the per-IP throttle above.
throttle_user = ratelimit(
    key=lambda group, request: "%s:%s" % (client_ip(request), (request.POST.get("username") or "").strip().lower()),
    rate=settings.RATE_LOGIN_USER,
    method="POST",
    block=True,
)
admin.site.login = throttle_login(throttle_user(admin.site.login))
urlpatterns = [
    path("", views.home, name="home"),
    path("books/", views.books, name="books"),
    path("book/<int:pk>/", views.book_detail, name="book"),
    path("authors/", views.authors, name="authors"),
    path("author/<int:pk>/", views.author_detail, name="author"),
    path("change/propose/", views.change_propose, name="change_propose"),
    path("api/jobs/", job_views.jobs, name="jobs"),
    path(
        "password/",
        auth.PasswordChangeView.as_view(
            template_name="registration/password.html", success_url=reverse_lazy("password_done")
        ),
        name="password",
    ),
    path(
        "password/done/",
        auth.PasswordChangeDoneView.as_view(template_name="registration/password_done.html"),
        name="password_done",
    ),
    path("login/", throttle_login(throttle_user(views.AllowedLoginView.as_view())), name="login"),
    path("logout/", auth.LogoutView.as_view(), name="logout"),
    path(
        "password-reset/<uidb64>/<token>/",
        auth.PasswordResetConfirmView.as_view(template_name="registration/password_reset_confirm.html"),
        name="password_reset_confirm",
    ),
    path(
        "password-reset/complete/",
        auth.PasswordResetCompleteView.as_view(template_name="registration/password_reset_complete.html"),
        name="password_reset_complete",
    ),
    path("link-search/", views.link_search, name="link_search"),
    path("robots.txt", lambda request: HttpResponse("User-agent: *\nDisallow: /\n", content_type="text/plain")),
    path("%s/" % settings.ADMIN_URL, admin.site.urls),
]
for _name, _meta in views._ENTITY.items():
    _kind = "str" if _meta.get("str_pk") else "int"
    urlpatterns += [
        path(_meta["path"][1:], views.entity, {"name": _name}, name=_meta["list"]),
        path(
            "%s/<%s:pk>/" % (_meta.get("url", _meta["detail"]), _kind),
            views.entity,
            {"name": _name},
            name=_meta["detail"],
        ),
    ]
