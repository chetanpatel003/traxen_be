from django.contrib import admin
from django.urls import path, include

urlpatterns = [
    path('admin/', admin.site.urls),
    path('sms/', include('sms_parser.urls')),
    path('api/', include('api.urls')),
]
