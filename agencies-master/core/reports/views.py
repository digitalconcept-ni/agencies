from datetime import datetime
from decimal import Decimal, ROUND_HALF_UP

from django.db.models import Sum, FloatField, Q, F, DecimalField
from django.db.models.functions import Coalesce
from django.http import JsonResponse
from django.urls import reverse_lazy
from django.views.generic import FormView

from core.pos.mixins import ValidatePermissionRequiredMixin
from core.pos.models import Sale, SaleProduct
from core.reports.forms import ReportForm
from core.user.models import User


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

                # 6. Cálculo de comisión
                commission_amount = (grand_total_money * (commission_pct / Decimal('100'))).quantize(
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
                    'summary': {
                        'total_cant': float(grand_total_cant),
                        'total_money': float(grand_total_money),
                        'commission_pct': float(commission_pct),
                        'commission_amount': float(commission_amount),
                    },
                }
            # elif action == 'search_sale_presale':
            #     start_date = request.POST.get('start_date', '').strip()
            #     end_date = request.POST.get('end_date', '').strip()
            #     presale = request.POST.get('presale', 'all').strip()
            #
            #     # Filtro flexible de tipo de ítem: 'ALL' (ambos), 'PRODUCT' (solo productos con stock), 'SERVICE' (solo servicios)
            #     item_type_filter = request.POST.get('item_type', 'ALL').strip().upper()
            #
            #     # Opcional: si deseas filtrar solo facturas en estado preventa (applied=False)
            #     only_presale = request.POST.get('only_presale', 'false').lower() == 'true'
            #
            #     # Porcentaje de comisión
            #     raw_pct = request.POST.get('commission_pct', '50').strip() or '50'
            #     commission_pct = Decimal(str(raw_pct))
            #
            #     # 1. Consulta base: rango de fechas, sin devoluciones y SIEMPRE con commission_user asignado
            #     query = SaleProduct.objects.filter(
            #         sale__date_joined__range=[start_date, end_date],
            #         restore=False,
            #         sale__commission_user__isnull=False,
            #     )
            #
            #     # Si necesitas filtrar específicamente por estado de preventa (no aplicadas aún)
            #     if only_presale:
            #         query = query.filter(sale__applied=False)
            #
            #     # 2. Filtro flexible por tipo de producto / servicio
            #     if item_type_filter == 'PRODUCT':
            #         query = query.filter(product__item_type='PRODUCT', product__is_inventoried=True)
            #     elif item_type_filter == 'SERVICE':
            #         query = query.filter(product__item_type='SERVICE')
            #     elif item_type_filter == 'ALL':
            #         query = query.filter(product__item_type__in=['PRODUCT', 'SERVICE'])
            #
            #     # 3. Filtro por vendedor a comisionar (commission_user)
            #     presale_label = 'Todos los vendedores'
            #     presale_phone = ''
            #     if presale != 'all':
            #         if not presale.isdigit():
            #             raise ValueError('ID de vendedor inválido.')
            #
            #         user_obj = User.objects.filter(pk=int(presale)).only('id', 'username').first()
            #         presale_label = user_obj.username if user_obj else str(presale)
            #         presale_phone = user_obj.phone_number if user_obj else ''
            #         query = query.filter(sale__commission_user_id=int(presale))
            #
            #     # 4. Agregación en PostgreSQL (1 sola consulta)
            #     report_qs = (
            #         query.values(
            #             'product__category__name',
            #             'product__brand__name',
            #             'product__name',
            #             'product__item_type',
            #         )
            #         .annotate(
            #             total_cant=Coalesce(
            #                 Sum('cant'),
            #                 Decimal('0.00'),
            #                 output_field=DecimalField(max_digits=12, decimal_places=2),
            #             ),
            #             total_money=Coalesce(
            #                 Sum(F('price') * F('cant')),
            #                 Decimal('0.00'),
            #                 output_field=DecimalField(max_digits=12, decimal_places=2),
            #             ),
            #         )
            #         .order_by('-total_money')
            #     )
            #
            #     # 5. Armado de filas para DataTables + totales globales
            #     sold = []
            #     grand_total_money = Decimal('0.00')
            #     grand_total_cant = Decimal('0.00')
            #
            #     for idx, row in enumerate(report_qs, start=1):
            #         money = row['total_money']
            #         cant = row['total_cant']
            #         grand_total_money += money
            #         grand_total_cant += cant
            #
            #         sold.append({
            #             'nro': idx,
            #             'category': row['product__category__name'] or 'Sin categoría',
            #             'brand': row['product__brand__name'] or 'Sin marca',
            #             'product': row['product__name'],
            #             'item_type': row['product__item_type'],
            #             'cant': float(cant),
            #             'total_money': float(money),
            #         })
            #
            #     # 6. Cálculo exacto de comisión
            #     commission_amount = (grand_total_money * (commission_pct / Decimal('100'))).quantize(
            #         Decimal('0.01'), rounding=ROUND_HALF_UP
            #     )
            #
            #     data = {
            #         'presale_name': presale_label,
            #         'presale_phone': presale_phone,
            #         'item_type': item_type_filter,
            #         'items': sold,
            #         'start_date': start_date,
            #         'end_date': end_date,
            #         'summary': {
            #             'total_cant': float(grand_total_cant),
            #             'total_money': float(grand_total_money),
            #             'commission_pct': float(commission_pct),
            #             'commission_amount': float(commission_amount),
            #         },
            #     }
            #     print(data['items'])
            #     print(data['summary'])
            else:
                data['error'] = 'Ha ocurrido un error'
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
