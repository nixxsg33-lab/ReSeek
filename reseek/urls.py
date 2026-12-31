from django.contrib import admin
from django.urls import path, include
from django.contrib.auth.views import LoginView
from reports.forms import ReactivatingLoginForm
urlpatterns = [path('admin/', admin.site.urls), path('accounts/login/', LoginView.as_view(authentication_form=ReactivatingLoginForm), name='login'),
    path('accounts/', include('django.contrib.auth.urls')),
    path('', include('reports.urls'))]
