# services.py
from django.db import transaction
from core.pos.models import Sale
# from .signals import bump_dashboard_version  # El helper de caché del dashboard

def apply_credit_sale(sale_id: int, actor_user) -> Sale:
    if not actor_user.is_superuser:  # O tu permiso específico: actor_user.has_perm(...)
        raise PermissionError('No tiene permisos para cancelar facturas de crédito.')

    with transaction.atomic():
        sale = Sale.objects.select_for_update().get(pk=sale_id)

        if sale.payment != 'credit':
            raise ValueError('Esta factura no corresponde a una venta al crédito.')

        if sale.applied:
            raise ValueError('Esta factura ya fue cancelada anteriormente.')

        sale.applied = True
        sale.save(update_fields=['applied'])

    # Refresca el contador de "Facturas pendientes" en el dashboard
    # bump_dashboard_version()
    return sale