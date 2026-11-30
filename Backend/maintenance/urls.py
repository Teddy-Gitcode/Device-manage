from django.urls import path

from . import portal

app_name = "tech"

urlpatterns = [
    path("", portal.home, name="home"),
    path("login/", portal.LoginView.as_view(), name="login"),
    path("logout/", portal.logout_view, name="logout"),
    path("printers/<int:pk>/", portal.printer_detail, name="printer"),
    path("stock/", portal.stock, name="stock"),
    path("stock/<int:pk>/move/", portal.stock_move, name="stock_move"),
]
