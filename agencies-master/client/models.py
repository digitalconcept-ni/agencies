from django.db import models
from django_tenants.models import TenantMixin, DomainMixin

class Client(TenantMixin):
    name = models.CharField(max_length=100)
    handles_services = models.BooleanField(default=False, verbose_name="¿Presta servicios?")
    control_stock = models.BooleanField(default=False, verbose_name="¿Controla inventario?")

    # default true, schema will be automatically created and synced when it is saved
    auto_create_schema = True

class Domain(DomainMixin):
    pass
