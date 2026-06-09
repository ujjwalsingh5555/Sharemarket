"""
URL configuration for marketingProject project.

The `urlpatterns` list routes URLs to views. For more information please see:
    https://docs.djangoproject.com/en/6.0/topics/http/urls/
Examples:
Function views
    1. Add an import:  from my_app import views
    2. Add a URL to urlpatterns:  path('', views.home, name='home')
Class-based views
    1. Add an import:  from other_app.views import Home
    2. Add a URL to urlpatterns:  path('', Home.as_view(), name='home')
Including another URLconf
    1. Import the include() function: from django.urls import include, path
    2. Add a URL to urlpatterns:  path('blog/', include('blog.urls'))
"""
from django.contrib import admin
from django.urls import path
from . import views

urlpatterns = [
    path('admin/', admin.site.urls),
    path("", views.intraday_signal, name="home"),
    path("signal/", views.intraday_signal, name="intraday_signal"),
    path("api/groww/order/", views.groww_market_order, name="groww_market_order"),
    path("top-stocks/", views.top_stocks, name="top_stocks"),
    path("fno/", views.fno_scanner, name="fno_scanner"),
    path("fno/chain/<path:symbol>/", views.fno_chain, name="fno_chain"),
]
