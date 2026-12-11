import json
from django.db.models import Q
from core.pos.models import Product, ProductWarehouse, Warehouse  # Ajusta la ruta a tus modelos


def _format_billable_item(
    udm_map, product_id, code, name, udm, brand_name, tax,
    pvp, pvp2, pvp3, is_inventoried, item_type, item_control_stock,
    stock='', warehouse_id='', warehouse_name=''
):
    udm_display = udm_map.get(udm, udm or '')
    brand_str = f"{brand_name} " if brand_name else ""
    text = f"{code} | {brand_str}{name} {udm_display}".strip()

    if item_type == 'SERVICE':
        text = f"{text} [Servicio]"

    return {
        'id': product_id,
        'text': text,
        'full_name': text,
        'restore': False,
        'warehouse_name': warehouse_name or '',
        'warehouse_id': warehouse_id,
        'stock': f'{stock}' if stock is not None else '',
        'control_stock': item_control_stock,
        'is_inventoried': bool(is_inventoried),
        'item_type': item_type,
        'tax': tax,
        'pvp': pvp,
        'pvp_list': {
            'pvp': f'{pvp}',
            'pvp2': f'{pvp2}',
            'pvp3': f'{pvp3}',
        },
    }


def search_billable_items(user, term, control_stock=True, ids_exclude=None, handles_services=True):
    """
    Busca productos y servicios para Select2 en vistas de facturación (CreateView / UpdateView).
    Retorna una lista de diccionarios lista para JsonResponse.
    """
    # term = (term or '').strip()
    # if len(term) < 3:
    #     return []

    # Normaliza ids_exclude por si llega como string JSON o como lista
    if isinstance(ids_exclude, str):
        try:
            ids_exclude = json.loads(ids_exclude)
        except (ValueError, TypeError):
            ids_exclude = []
    exclude_ids = [int(i) for i in (ids_exclude or []) if str(i).isdigit()]

    udm_map = dict(Product.UDM_CHOICE)
    data = []

    # ==========================================================================
    # CASO 1: CON CONTROL ESTRICTO DE INVENTARIO
    # ==========================================================================
    if control_stock:
        user_warehouse_ids = list(
            Warehouse.objects.filter(user=user, status=1).values_list('id', flat=True)
        )

        # 1A. Productos físicos (exigen bodega, stock > 0 e is_inventoried=True)
        if user_warehouse_ids:
            pw_qs = (
                ProductWarehouse.objects.filter(
                    warehouse_id__in=user_warehouse_ids,
                    stock__gt=0,
                    product__item_type='PRODUCT',
                    product__is_inventoried=True,
                )
                .filter(
                    Q(product__name__icontains=term)
                    | Q(product__brand__name__icontains=term)
                    | Q(product__code__icontains=term)
                )
                .exclude(product_id__in=exclude_ids)
                .order_by('product__name', 'warehouse__name')
                .values(
                    'product_id', 'stock', 'warehouse_id', 'warehouse__name',
                    'product__name', 'product__code', 'product__udm',
                    'product__brand__name', 'product__is_inventoried',
                    'product__item_type', 'product__tax',
                    'product__pvp', 'product__pvp2', 'product__pvp3',
                )[:8]
            )

            for p in pw_qs:
                data.append(_format_billable_item(
                    udm_map=udm_map,
                    product_id=p['product_id'],
                    code=p['product__code'],
                    name=p['product__name'],
                    udm=p['product__udm'],
                    brand_name=p['product__brand__name'],
                    tax=p['product__tax'],
                    pvp=p['product__pvp'],
                    pvp2=p['product__pvp2'],
                    pvp3=p['product__pvp3'],
                    is_inventoried=p['product__is_inventoried'],
                    item_type=p['product__item_type'],
                    item_control_stock=True,
                    stock=p['stock'],
                    warehouse_id=p['warehouse_id'],
                    warehouse_name=p['warehouse__name'],
                ))

        # 1B. Servicios (ignoran bodega, stock e is_inventoried)
        if handles_services:
            services_qs = (
                Product.objects.filter(item_type='SERVICE')
                .filter(
                    Q(name__icontains=term)
                    | Q(brand__name__icontains=term)
                    | Q(code__icontains=term)
                )
                .exclude(id__in=exclude_ids)
                .order_by('name')
                .values(
                    'id', 'name', 'code', 'udm', 'brand__name',
                    'is_inventoried', 'item_type', 'tax',
                    'pvp', 'pvp2', 'pvp3',
                )[:5]
            )

            for p in services_qs:
                data.append(_format_billable_item(
                    udm_map=udm_map,
                    product_id=p['id'],
                    code=p['code'],
                    name=p['name'],
                    udm=p['udm'],
                    brand_name=p['brand__name'],
                    tax=p['tax'],
                    pvp=p['pvp'],
                    pvp2=p['pvp2'],
                    pvp3=p['pvp3'],
                    is_inventoried=False,
                    item_type=p['item_type'],
                    item_control_stock=False,
                ))

    # ==========================================================================
    # CASO 2: SIN CONTROL DE INVENTARIO (SOLO FACTURACIÓN)
    # ==========================================================================
    else:
        products_qs = (
            Product.objects.filter(is_inventoried=True).filter(
                Q(code__icontains=term)
                | Q(brand__name__icontains=term)
                | Q(name__icontains=term)
            )
            .exclude(id__in=exclude_ids)
            .order_by('name')
            .values(
                'id', 'stock', 'name', 'code', 'udm', 'brand__name',
                'is_inventoried', 'item_type', 'tax',
                'pvp', 'pvp2', 'pvp3',
            )[:10]
        )

        for p in products_qs:
            data.append(_format_billable_item(
                udm_map=udm_map,
                product_id=p['id'],
                code=p['code'],
                name=p['name'],
                udm=p['udm'],
                brand_name=p['brand__name'],
                tax=p['tax'],
                pvp=p['pvp'],
                pvp2=p['pvp2'],
                pvp3=p['pvp3'],
                is_inventoried=p['is_inventoried'],
                item_type=p['item_type'],
                item_control_stock=False,
                stock=p['stock'],
            ))

    return data