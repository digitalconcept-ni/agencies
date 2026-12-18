from datetime import datetime
from decimal import Decimal, ROUND_HALF_UP

from django.db.models import Sum, FloatField, Q, F, DecimalField, Count
from django.db.models.functions import Coalesce
from django.http import JsonResponse, HttpResponse
from django.template.loader import render_to_string
from django.urls import reverse_lazy
from django.views.generic import FormView
from weasyprint import HTML

from core.pos.mixins import ValidatePermissionRequiredMixin
from core.pos.models import Sale, SaleProduct
from core.reports.forms import ReportForm
from core.reports.services.built_report import build_executive_report
from core.user.models import User

SALES_MODE_LABELS = {
    'ALL': 'Unificado (Comisiones + Piso)',
    'COMMISSION': 'Solo Comisiones / Preventa',
    'FLOOR': 'Solo Ventas de Piso',
}


class ReportSaleView(ValidatePermissionRequiredMixin, FormView):
    template_name = 'sale/report.html'
    form_class = ReportForm

    def post(self, request, *args, **kwargs):
        data = {}
        try:
            action = request.POST['action']
            if action == 'search_sale':
                data = []
                start_date = request.POST.get('start_date', '')
                end_date = request.POST.get('end_date', '')
                queryset = Sale.objects.select_related()
                if len(start_date) and len(end_date):
                    queryset = queryset.filter(date_joined__range=[start_date, end_date])
                for s in queryset:
                    data.append([
                        s.id,
                        s.client.names,
                        s.date_joined.strftime('%Y-%m-%d'),
                        f'{s.subtotal:.2f}',
                        f'{s.total_iva:.2f}',
                        f'{s.total:.2f}',
                    ])

                subtotal = queryset.aggregate(r=Coalesce(Sum('subtotal'), 0, output_field=FloatField())).get('r')
                iva = queryset.aggregate(r=Coalesce(Sum('total_iva'), 0, output_field=FloatField())).get('r')
                total = queryset.aggregate(r=Coalesce(Sum('total'), 0, output_field=FloatField())).get('r')

                data.append([
                    '---',
                    '---',
                    '---',
                    f'{subtotal:.2f}',
                    f'{iva:.2f}',
                    f'{total:.2f}',
                ])
            elif action == 'search_presale_info':
                now = datetime.now()
                query = Sale.objects.select_related().filter(Q(date_joined__exact=now) & Q(user_id=request.POST['id']))
                if query.count() != 0:
                    totalMoney = query.aggregate(result=Sum(F('total'))).get('result')
                    totalSales = query.count()
                    u = query.order_by('time_joined').last()
                    data = [[request.POST['id'], f'{totalSales}', f'{totalMoney:.2f}', f'{u.client.names}',
                             f'{u.time_joined.strftime("%H:%M:%S")}']]
                    print(data)
                else:
                    data['info'] = 'No se encontraron ventas de hoy'

            elif action == 'export-executive-pdf':
                today_str = datetime.now().strftime('%Y-%m-%d')
                start_date = request.POST.get('start_date', today_str).strip()
                end_date = request.POST.get('end_date', today_str).strip()
                include_detail = request.POST.get('include_detail', 'true').lower() == 'true'
                sales_mode = request.POST.get('sales_mode', 'ALL').strip().upper()

                # Manejo flexible del selector "Selecciona el usuario" ('', 'all' o ID numérico)
                raw_user = request.GET.get('user_id', '').strip()
                user_id = int(raw_user) if raw_user.isdigit() else None

                selected_seller_name = None
                if user_id:
                    user_obj = User.objects.filter(pk=user_id).only('username', 'first_name', 'last_name').first()
                    if user_obj:
                        selected_seller_name = user_obj.get_full_name() or user_obj.username

                report = build_executive_report(
                    start_date=start_date,
                    end_date=end_date,
                    include_detail=include_detail,
                    user_id=user_id,
                )

                company_name = getattr(request.tenant, 'name', 'Mi Empresa')

                html_string = render_to_string(
                    'executive_report_pdf.html',
                    {
                        'report': report,
                        'company_name': company_name,
                        'is_single_user': bool(user_id),
                        'selected_seller_name': selected_seller_name,
                        'sales_mode_label': SALES_MODE_LABELS.get(sales_mode, 'Unificado'),
                        'generated_at': datetime.now().strftime('%Y-%m-%d %H:%M'),
                        'generated_by': request.user.get_full_name() or request.user.username,
                    },
                )

                pdf_bytes = HTML(string=html_string, base_url=request.build_absolute_uri('/')).write_pdf()

                prefix = f"Reporte_{selected_seller_name}" if selected_seller_name else "Reporte_Ejecutivo_General"
                filename = f"{prefix}_{start_date}_a_{end_date}.pdf".replace(' ', '_')

                response = HttpResponse(pdf_bytes, content_type='application/pdf')
                response['Content-Disposition'] = f'inline; filename="{filename}"'
                # data['pdf_file'] = filename
                print(data)
                return response


            elif action == 'search_sale_presale':
                start_date = request.POST.get('start_date', '').strip()
                end_date = request.POST.get('end_date', '').strip()
                presale = request.POST.get('presale', 'all').strip()

                # Filtro de tipo de ítem: 'ALL', 'PRODUCT', 'SERVICE'
                item_type_filter = request.POST.get('item_type', 'ALL').strip().upper()

                # Modo de atribución de ventas:
                # 'ALL'        -> Unificado (commission_user si existe; si es NULL, cae a sale.user)
                # 'COMMISSION' -> Solo ventas con comisionista asignado (preventa/comisión)
                # 'FLOOR'      -> Solo ventas de piso/mostrador (sin commission_user)
                sales_mode = request.POST.get('sales_mode', 'ALL').strip().upper()

                only_presale = request.POST.get('only_presale', 'false').lower() == 'true'
                raw_pct = request.POST.get('commission_pct', '50').strip() or '50'
                commission_pct = Decimal(str(raw_pct))

                # 1. Consulta base (sin forzar commission_user__isnull=False todavía)
                query = SaleProduct.objects.filter(
                    sale__date_joined__range=[start_date, end_date],
                    restore=False,
                )

                if only_presale:
                    query = query.filter(sale__applied=False)

                # 2. Filtro por tipo de ítem
                if item_type_filter == 'PRODUCT':
                    query = query.filter(product__item_type='PRODUCT', product__is_inventoried=True)
                elif item_type_filter == 'SERVICE':
                    query = query.filter(product__item_type='SERVICE')
                elif item_type_filter == 'ALL':
                    query = query.filter(product__item_type__in=['PRODUCT', 'SERVICE'])

                # 3. Filtro por modo de venta (Piso vs Comisión vs Unificado) y vendedor
                presale_label = 'Todos los vendedores'
                presale_phone = ''
                user_id = None

                if presale != 'all':
                    if not presale.isdigit():
                        raise ValueError('ID de vendedor inválido.')
                    user_id = int(presale)
                    # Incluimos 'phone_number' en .only() para evitar una segunda consulta SQL
                    user_obj = User.objects.filter(pk=user_id).only('id', 'username', 'phone_number').first()
                    presale_label = user_obj.username if user_obj else str(presale)
                    presale_phone = (user_obj.phone_number or '') if user_obj else ''

                if sales_mode == 'COMMISSION':
                    query = query.filter(sale__commission_user__isnull=False)
                    if user_id:
                        query = query.filter(sale__commission_user_id=user_id)

                elif sales_mode == 'FLOOR':
                    query = query.filter(sale__commission_user__isnull=True)
                    if user_id:
                        query = query.filter(sale__user_id=user_id)

                else:  # 'ALL' (Atribución efectiva sin doble conteo)
                    if user_id:
                        query = query.filter(
                            Q(sale__commission_user_id=user_id)
                            | (Q(sale__commission_user__isnull=True) & Q(sale__user_id=user_id))
                        )

                # 4. Agregación en PostgreSQL (1 sola consulta)
                report_qs = (
                    query.values(
                        'product__category__name',
                        'product__brand__name',
                        'product__name',
                        'product__item_type',
                    )
                    .annotate(
                        total_cant=Coalesce(
                            Sum('cant'),
                            Decimal('0.00'),
                            output_field=DecimalField(max_digits=12, decimal_places=2),
                        ),
                        total_money=Coalesce(
                            Sum(F('price') * F('cant')),
                            Decimal('0.00'),
                            output_field=DecimalField(max_digits=12, decimal_places=2),
                        ),
                    )
                    .order_by('-total_money')
                )

                # 5. Armado de filas + totales globales
                sold = []
                grand_total_money = Decimal('0.00')
                grand_total_cant = Decimal('0.00')

                for idx, row in enumerate(report_qs, start=1):
                    money = row['total_money']
                    cant = row['total_cant']
                    grand_total_money += money
                    grand_total_cant += cant

                    sold.append({
                        'nro': idx,
                        'category': row['product__category__name'] or 'Sin categoría',
                        'brand': row['product__brand__name'] or 'Sin marca',
                        'product': row['product__name'],
                        'item_type': row['product__item_type'],
                        'cant': float(cant),
                        'total_money': float(money),
                    })

                    # 5.5 Desglose por método de pago (1 sola consulta sobre el mismo query filtrado)
                    line_total = F('price') * F('cant')
                    dec_field = DecimalField(max_digits=12, decimal_places=2)
                    zero = Decimal('0.00')

                    payment_agg = query.aggregate(
                        cash_total=Coalesce(Sum(line_total, filter=Q(sale__payment='cash')), zero,
                                            output_field=dec_field),
                        cash_count=Count('sale_id', filter=Q(sale__payment='cash'), distinct=True),

                        pos_total=Coalesce(Sum(line_total, filter=Q(sale__payment='pos')), zero,
                                           output_field=dec_field),
                        pos_count=Count('sale_id', filter=Q(sale__payment='pos'), distinct=True),

                        transfer_total=Coalesce(Sum(line_total, filter=Q(sale__payment='transfer')), zero,
                                                output_field=dec_field),
                        transfer_count=Count('sale_id', filter=Q(sale__payment='transfer'), distinct=True),

                        credit_total=Coalesce(Sum(line_total, filter=Q(sale__payment='credit')), zero,
                                              output_field=dec_field),
                        credit_count=Count('sale_id', filter=Q(sale__payment='credit'), distinct=True),
                    )

                    payments_summary = {
                        'cash': {
                            'label': 'Efectivo',
                            'total': float(payment_agg['cash_total']),
                            'count': payment_agg['cash_count'],
                        },
                        'pos': {
                            'label': 'POS',
                            'total': float(payment_agg['pos_total']),
                            'count': payment_agg['pos_count'],
                        },
                        'transfer': {
                            'label': 'Transferencia',
                            'total': float(payment_agg['transfer_total']),
                            'count': payment_agg['transfer_count'],
                        },
                        'credit': {
                            'label': 'Crédito',
                            'total': float(payment_agg['credit_total']),
                            'count': payment_agg['credit_count'],
                        },
                    }

                # 6. Cálculo de comisión
                commission_amount = (grand_total_money * (commission_pct / Decimal('100'))).quantize(
                    Decimal('0.01'), rounding=ROUND_HALF_UP
                )

                # Validacion si el usuario consultado actualmente tiene credito pendientes
                pending_credits = []
                total_pending_credit = Decimal('0.00')

                if user_id:
                    credits_qs = (
                        Sale.objects.filter(
                            client__employee_user_id=user_id,
                            payment='credit',
                            applied=False,
                        )
                        .only('id', 'date_joined', 'purchase_order', 'total')
                        .order_by('date_joined')
                    )

                    for c in credits_qs:
                        total_pending_credit += c.total
                        pending_credits.append({
                            'id': c.id,
                            'date': c.date_joined.strftime('%Y-%m-%d'),
                            'purchase_order': c.purchase_order or f'#{c.id}',
                            'total': float(c.total),
                        })

                net_to_pay = (commission_amount - total_pending_credit).quantize(
                    Decimal('0.01'), rounding=ROUND_HALF_UP
                )

                data = {
                    'presale_name': presale_label,
                    'presale_phone': presale_phone,
                    'item_type': item_type_filter,
                    'sales_mode': sales_mode,
                    'items': sold,
                    'start_date': start_date,
                    'end_date': end_date,
                    'pending_credits': pending_credits,
                    'payments': payments_summary,
                    'summary': {
                        'total_cant': float(grand_total_cant),
                        'total_money': float(grand_total_money),
                        'cash_total': float(payment_agg['cash_total']),
                        'pos_total': float(payment_agg['pos_total']),
                        'transfer_total': float(payment_agg['transfer_total']),
                        'credit_total': float(payment_agg['credit_total']),
                        'commission_pct': float(commission_pct),
                        'commission_amount': float(commission_amount),
                        'total_pending_credit': float(total_pending_credit),
                        'net_to_pay': float(net_to_pay),
                    },
                }

            else:
                data['error'] = 'Ha ocurrido un error con el action'
        except Exception as e:
            data['error'] = str(e)
        return JsonResponse(data, safe=False)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['title'] = 'Reportes'
        context['entity'] = 'Reportes'
        context['pre_sales'] = User.objects.filter(presale=True)
        context['list_url'] = reverse_lazy('sale_report')
        return context
