from collections import defaultdict
from datetime import datetime, timedelta
from decimal import Decimal, ROUND_HALF_UP

from django.db.models import Count, DecimalField, Q, Sum, Value
from django.db.models.functions import Coalesce

from core.pos.models import Sale, SaleProduct

PAYMENT_LABELS = {
    'cash': 'Efectivo',
    'pos': 'POS',
    'trasnfer': 'Transferencia',
    'credit': 'Crédito',
}

DEC_FIELD = DecimalField(max_digits=14, decimal_places=2)
ZERO = Decimal('0.00')


def _parse_date(date_str):
    if isinstance(date_str, str):
        return datetime.strptime(date_str.strip(), '%Y-%m-%d').date()
    return date_str


def build_executive_report(start_date, end_date, include_detail=True, user_id=None):
    """
    Genera el dataset completo y cuadrado para el Reporte Ejecutivo (General o Individual).
    """
    d_start = _parse_date(start_date)
    d_end = _parse_date(end_date)
    period_days = (d_end - d_start).days + 1

    prev_end = d_start - timedelta(days=1)
    prev_start = prev_end - timedelta(days=period_days - 1)

    sales_qs = Sale.objects.filter(date_joined__range=[d_start, d_end])
    items_qs = SaleProduct.objects.filter(sale__date_joined__range=[d_start, d_end], restore=False)
    returns_qs = SaleProduct.objects.filter(sale__date_joined__range=[d_start, d_end], restore=True)
    prev_sales_qs = Sale.objects.filter(date_joined__range=[prev_start, prev_end])

    # Filtro unificado opcional por modo de venta
    # if sales_mode == 'COMMISSION':
    #     sales_qs = sales_qs.filter(commission_user__isnull=False)
    #     items_qs = items_qs.filter(sale__commission_user__isnull=False)
    #     returns_qs = returns_qs.filter(sale__commission_user__isnull=False)
    #     prev_sales_qs = prev_sales_qs.filter(commission_user__isnull=False)
    # elif sales_mode == 'FLOOR':
    #     sales_qs = sales_qs.filter(commission_user__isnull=True)
    #     items_qs = items_qs.filter(sale__commission_user__isnull=True)
    #     returns_qs = returns_qs.filter(sale__commission_user__isnull=True)
    #     prev_sales_qs = prev_sales_qs.filter(commission_user__isnull=True)

    # Filtro unificado opcional por vendedor (atribución efectiva sin doble conteo)
    if user_id:
        sale_user_q = (
            Q(commission_user_id=user_id)
            | (Q(commission_user__isnull=True) & Q(user_id=user_id))
        )
        item_user_q = (
            Q(sale__commission_user_id=user_id)
            | (Q(sale__commission_user__isnull=True) & Q(sale__user_id=user_id))
        )
        sales_qs = sales_qs.filter(sale_user_q)
        items_qs = items_qs.filter(item_user_q)
        returns_qs = returns_qs.filter(item_user_q)
        prev_sales_qs = prev_sales_qs.filter(sale_user_q)

    # ------------------------------------------------------------------
    # CONSULTA 1: Totales de cabecera (Sale) + Desglose por método de pago
    # ------------------------------------------------------------------
    header_agg = sales_qs.aggregate(
        invoices_count=Count('id'),
        total_discount=Coalesce(Sum('discount'), ZERO, output_field=DEC_FIELD),
        total_iva=Coalesce(Sum('total_iva'), ZERO, output_field=DEC_FIELD),
        grand_total_billed=Coalesce(Sum('total'), ZERO, output_field=DEC_FIELD),
        pay_cash=Coalesce(Sum('total', filter=Q(payment='cash')), ZERO, output_field=DEC_FIELD),
        pay_pos=Coalesce(Sum('total', filter=Q(payment='pos')), ZERO, output_field=DEC_FIELD),
        pay_transfer=Coalesce(Sum('total', filter=Q(payment='trasnfer')), ZERO, output_field=DEC_FIELD),
        pay_credit_paid=Coalesce(
            Sum('total', filter=Q(payment='credit', applied=True)), ZERO, output_field=DEC_FIELD
        ),
        pay_credit_pending=Coalesce(
            Sum('total', filter=Q(payment='credit', applied=False)), ZERO, output_field=DEC_FIELD
        ),
        pending_credit_count=Count('id', filter=Q(payment='credit', applied=False)),
    )

    grand_total = header_agg['grand_total_billed']
    invoices_count = header_agg['invoices_count'] or 0
    avg_ticket = (
        (grand_total / Decimal(invoices_count)).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)
        if invoices_count > 0 else ZERO
    )

    liquidity_total = (
        header_agg['pay_cash']
        + header_agg['pay_pos']
        + header_agg['pay_transfer']
        + header_agg['pay_credit_paid']
    )
    credit_pending_total = header_agg['pay_credit_pending']
    payments_sum = liquidity_total + credit_pending_total

    # ------------------------------------------------------------------
    # CONSULTA 2: Comparativo vs. Período Anterior + Devoluciones
    # ------------------------------------------------------------------
    prev_total = prev_sales_qs.aggregate(
        total=Coalesce(Sum('total'), ZERO, output_field=DEC_FIELD)
    )['total']

    growth_pct = None
    if prev_total > ZERO:
        growth_pct = float(
            (((grand_total - prev_total) / prev_total) * Decimal('100')).quantize(
                Decimal('0.1'), rounding=ROUND_HALF_UP
            )
        )

    returns_agg = returns_qs.aggregate(
        qty=Coalesce(Sum('cant'), 0),
        money=Coalesce(Sum('subtotal'), ZERO, output_field=DEC_FIELD),
    )

    # ------------------------------------------------------------------
    # CONSULTA 3: Resumen por Vendedor (Atribución efectiva + Mix + Créditos)
    # ------------------------------------------------------------------
    sellers_qs = (
        sales_qs.annotate(
            effective_seller=Coalesce('commission_user__username', 'user__username')
        )
        .values('effective_seller')
        .annotate(
            invoices=Count('id'),
            total_billed=Coalesce(Sum('total'), ZERO, output_field=DEC_FIELD),
            cash=Coalesce(Sum('total', filter=Q(payment='cash')), ZERO, output_field=DEC_FIELD),
            pos=Coalesce(Sum('total', filter=Q(payment='pos')), ZERO, output_field=DEC_FIELD),
            trasnfer=Coalesce(Sum('total', filter=Q(payment='trasnfer')), ZERO, output_field=DEC_FIELD),
            credit_paid=Coalesce(
                Sum('total', filter=Q(payment='credit', applied=True)), ZERO, output_field=DEC_FIELD
            ),
            credit_pending=Coalesce(
                Sum('total', filter=Q(payment='credit', applied=False)), ZERO, output_field=DEC_FIELD
            ),
            pending_credit_count=Count('id', filter=Q(payment='credit', applied=False)),
        )
        .order_by('-total_billed')
    )

    sellers_map = {}
    sellers_list = []

    for row in sellers_qs:
        name = row['effective_seller']
        billed = row['total_billed']
        total_credit = row['credit_paid'] + row['credit_pending']
        pm_values = {
            'cash': row['cash'],
            'pos': row['pos'],
            'trasnfer': row['trasnfer'],
            'credit': total_credit,
        }
        top_pm_key = max(pm_values, key=pm_values.get) if billed > ZERO else None

        seller_entry = {
            'seller': name,
            'invoices': row['invoices'],
            'total_billed': float(billed),
            'payments': {
                k: {
                    'label': PAYMENT_LABELS[k],
                    'amount': float(v),
                    'pct': float(((v / billed) * Decimal('100')).quantize(Decimal('0.1'))) if billed > ZERO else 0.0,
                }
                for k, v in pm_values.items()
            },
            'top_payment': PAYMENT_LABELS[top_pm_key] if top_pm_key else 'N/A',
            'credit_paid': float(row['credit_paid']),
            'credit_pending': float(row['credit_pending']),
            'pending_credit_count': row['pending_credit_count'],
            'pending_invoices': [],
            'items_total': 0.0,
            'items_qty': 0,
            'items': [],
        }
        sellers_map[name] = seller_entry
        sellers_list.append(seller_entry)

    if header_agg['pending_credit_count'] > 0:
        pending_qs = (
            sales_qs.filter(payment='credit', applied=False)
            .annotate(effective_seller=Coalesce('commission_user__username', 'user__username'))
            .values(
                'effective_seller',
                'id',
                'purchase_order',
                'date_joined',
                'end',
                'total',
                'client__names',
            )
            .order_by('date_joined')
        )
        for p in pending_qs:
            seller_entry = sellers_map.get(p['effective_seller'])
            if seller_entry:
                seller_entry['pending_invoices'].append({
                    'id': p['id'],
                    'order': p['purchase_order'] or f"#{p['id']}",
                    'client': p['client__names'],
                    'date': p['date_joined'].strftime('%Y-%m-%d'),
                    'due_date': p['end'].strftime('%Y-%m-%d') if p['end'] else 'Sin fecha',
                    'total': float(p['total']),
                })

    # ------------------------------------------------------------------
    # CONSULTA 4: Detalle de Productos/Servicios por Vendedor
    # ------------------------------------------------------------------
    seller_items_qs = (
        items_qs.annotate(
            effective_seller=Coalesce('sale__commission_user__username', 'sale__user__username')
        )
        .values('effective_seller', 'product__name', 'product__item_type')
        .annotate(
            qty=Coalesce(Sum('cant'), 0),
            money=Coalesce(Sum('subtotal'), ZERO, output_field=DEC_FIELD),
        )
        .order_by('effective_seller', '-money')
    )

    gross_items_total = ZERO
    for row in seller_items_qs:
        money = row['money']
        qty = row['qty']
        gross_items_total += money

        seller_entry = sellers_map.get(row['effective_seller'])
        if seller_entry:
            seller_entry['items_total'] = round(seller_entry['items_total'] + float(money), 2)
            seller_entry['items_qty'] += qty
            if include_detail:
                seller_entry['items'].append({
                    'product': row['product__name'],
                    'item_type': 'Servicio' if row['product__item_type'] == 'SERVICE' else 'Producto',
                    'qty': qty,
                    'total': float(money),
                })

    # ------------------------------------------------------------------
    # CONSULTA 5: Ranking de Bodegas Activas + Detalle de Productos
    # ------------------------------------------------------------------
    warehouse_items_qs = (
        items_qs.annotate(
            warehouse_label=Coalesce('warehouse__name', Value('Servicios / Sin Bodega'))
        )
        .values('warehouse_label', 'product__name', 'product__item_type')
        .annotate(
            qty=Coalesce(Sum('cant'), 0),
            money=Coalesce(Sum('subtotal'), ZERO, output_field=DEC_FIELD),
        )
        .order_by('warehouse_label', '-money')
    )

    warehouses_dict = defaultdict(lambda: {'warehouse': '', 'total': ZERO, 'qty': 0, 'items': []})
    for row in warehouse_items_qs:
        w_name = row['warehouse_label']
        w = warehouses_dict[w_name]
        w['warehouse'] = w_name
        w['total'] += row['money']
        w['qty'] += row['qty']
        if include_detail:
            w['items'].append({
                'product': row['product__name'],
                'item_type': 'Servicio' if row['product__item_type'] == 'SERVICE' else 'Producto',
                'qty': row['qty'],
                'total': float(row['money']),
            })

    warehouses_list = sorted(
        [
            {
                'warehouse': w['warehouse'],
                'qty': w['qty'],
                'total': float(w['total']),
                'pct': float(((w['total'] / gross_items_total) * Decimal('100')).quantize(Decimal('0.1')))
                if gross_items_total > ZERO else 0.0,
                'items': w['items'],
            }
            for w in warehouses_dict.values()
        ],
        key=lambda x: x['total'],
        reverse=True,
    )

    # ------------------------------------------------------------------
    # CONSULTA 6: Top 5 Productos/Servicios Estrella del Período
    # ------------------------------------------------------------------
    top_products_qs = (
        items_qs.values('product__name', 'product__item_type')
        .annotate(
            qty=Coalesce(Sum('cant'), 0),
            money=Coalesce(Sum('subtotal'), ZERO, output_field=DEC_FIELD),
        )
        .order_by('-money')[:5]
    )

    top_products = [
        {
            'product': r['product__name'],
            'item_type': 'Servicio' if r['product__item_type'] == 'SERVICE' else 'Producto',
            'qty': r['qty'],
            'total': float(r['money']),
            'pct': float(((r['money'] / gross_items_total) * Decimal('100')).quantize(Decimal('0.1')))
            if gross_items_total > ZERO else 0.0,
        }
        for r in top_products_qs
    ]

    # ------------------------------------------------------------------
    # Cuadre de Control (Reconciliación final)
    # ------------------------------------------------------------------
    expected_from_items = gross_items_total - header_agg['total_discount'] + header_agg['total_iva']
    reconciliation_diff = (grand_total - payments_sum).quantize(Decimal('0.01'))

    return {
        'period': {
            'start_date': d_start.strftime('%Y-%m-%d'),
            'end_date': d_end.strftime('%Y-%m-%d'),
            'days': period_days,
            'prev_start': prev_start.strftime('%Y-%m-%d'),
            'prev_end': prev_end.strftime('%Y-%m-%d'),
        },
        'kpis': {
            'grand_total': float(grand_total),
            'liquidity_total': float(liquidity_total),
            'credit_total': float(credit_pending_total),
            'invoices_count': invoices_count,
            'avg_ticket': float(avg_ticket),
            'prev_total': float(prev_total),
            'growth_pct': growth_pct,
        },
        'reconciliation': {
            'gross_items_total': float(gross_items_total),
            'total_discount': float(header_agg['total_discount']),
            'total_iva': float(header_agg['total_iva']),
            'expected_from_items': float(expected_from_items),
            'grand_total_billed': float(grand_total),
            'payments_breakdown': {
                'Efectivo': float(header_agg['pay_cash']),
                'POS': float(header_agg['pay_pos']),
                'Transferencia': float(header_agg['pay_transfer']),
                'Crédito (Cancelado)': float(header_agg['pay_credit_paid']),
                'Crédito (Pendiente)': float(header_agg['pay_credit_pending']),
            },
            'payments_sum': float(payments_sum),
            'diff': float(reconciliation_diff),
            'warehouses_sum': round(sum(w['total'] for w in warehouses_list), 2),
            'sellers_sum': round(sum(s['total_billed'] for s in sellers_list), 2),
        },
        'returns': {
            'qty': returns_agg['qty'],
            'money': float(returns_agg['money']),
        },
        'top_products': top_products,
        'sellers': sellers_list,
        'warehouses': warehouses_list,
        'include_detail': include_detail,
    }