from django.urls import path
from api import views

urlpatterns = [
    path('', views.frontend, name='frontend'),
    path('api/health', views.health, name='health'),
    path('api/network', views.network, name='network'),
    path('api/collector', views.collector, name='collector'),
    path('api/station-timetable', views.station_departures, name='station-timetable'),
    path('api/recommendations', views.recommendations, name='recommendations'),
    path('api/trip/update', views.trip_update, name='trip-update'),
    path('api/route/shift', views.route_shift, name='route-shift'),
    path('api/route/track', views.route_track, name='route-track'),
    path('api/assistant', views.assistant_view, name='assistant'),
]
