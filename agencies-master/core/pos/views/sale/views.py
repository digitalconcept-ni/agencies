import json
from datetime import datetime
from django.conf import settings
from django.contrib.auth.mixins import LoginRequiredMixin
from django.core.cache import cache
from django.db import transaction
from django.db.models import Q, Sum, F
from django.http import HttpResponse
from django.http import JsonResponse, HttpResponseRedirect
from django.template.loader import get_template
from django.urls import reverse_lazy
from django.views.generic import CreateView, FormView, UpdateView, View
import os

from core.pos.choices import personalized_invoice
from core.pos.mergerPdfFiles import mergerPdf
from core.pos.wharehouse_control import COMPANY
from core.user.models import User

# os.add_dll_directory(r"C:\Program Files\GTK3-Runtime Win64\bin")
from weasyprint import HTML, CSS

from core.pos.forms import SaleForm, ClientForm, SaleMovilForm
from core.pos.mixins import ValidatePermissionRequiredMixin, ExistsCompanyMixin, deviceVerificationMixin
from client.models import Client
from core.pos.models import Sale, Product, SaleProduct, Client, Company, ProductWarehouse
from core.reports.forms import ReportForm


class SaleListView(ExistsCompanyMixin, ValidatePermissionRequiredMixin, FormView):
    form_class = ReportForm
    template_name = 'sale/list.html'
    permission_required = 'view_sale'

    # def get(self, request, *args, **kwargs):
    #     key = f'cache_{request.tenant.id}'  # Creamos la clave del tenant
    #     cached = cache.get(key)  # buscamos en cache la clave del tenant
    #
    #     # si la clave no existe en cacha la creamso y asignamos los valores
    #     if cached is None:
    #         company = Company.objects.select_related().first()
    #         cache.set(key, f'{company.control_stock}')
    #     return super().get(request, *args, **kwargs)

    def guide(self, param: dict):
        data = {}
        try:
            dirname = os.path.join(settings.MEDIA_ROOT, 'merger')
            directorySchema = os.path.join(dirname, param['tenant'])
            if not os.path.isdir(dirname):
                os.mkdir(dirname)

            if not os.path.exists(directorySchema):
                os.mkdir(directorySchema)

            now = datetime.now()
            user = param['user']
            today = str(now.date())
            hour = f'{now.hour}:{now.minute}'
            # today = '2025-04-07'
            id = int(param['id'])
            sale = Sale.objects.select_related().filter(date_joined=param['dateGuide'], user_id=id)

            if param['startHour'] != '' and param['endHour'] != '':
                sale = sale.filter(Q(time_joined__range=(param['startHour'], param['endHour'])))

            querySales = sale.filter(endofday=param['rePrint'])

            # COLLECT ALL THE SALES FOR ESPESIFIC USER
            detailProducts = querySales.order_by('-saleproduct__product__category_id').values(
                'saleproduct__product__category__name', 'saleproduct__product__code', 'saleproduct__product__name',
                'saleproduct__price').annotate(cant=Sum('saleproduct__cant')).annotate(
                subtotal=Sum('saleproduct__subtotal'))

            if detailProducts.count() != 0:
                # CALCULATE INVOICE
                iva = querySales.aggregate(result=Sum(F('total_iva'))).get('result')
                subtotal = 0.00
                totalProducts = 0
                for det in detailProducts:
                    subtotal += float(det['subtotal'])
                    totalProducts += det['cant']
                totalInvoice = subtotal + float(iva)
                calculate = {'subtotal': subtotal, 'iva': 0.15, 'total_iva': float(iva), 'total': totalInvoice,
                             'all_product': totalProducts}

                # CREATE A PDF FOR THE GUIDE TO DAY
                template = get_template('sale/guide.html')
                context = {
                    'user': user,
                    'products': detailProducts,
                    'calculate': calculate,
                    'company': Company.objects.first(),
                    'today': today,
                    'hour': hour,
                    'icon': f'{settings.MEDIA_URL}logo.png'
                }
                html = template.render(context)
                css_url = os.path.join(settings.BASE_DIR, 'static/lib/bootstrap-4.6.0/css/bootstrap.min.css')
                pdfGruide = HTML(string=html, base_url=param['uri']).write_pdf(
                    stylesheets=[CSS(css_url)])
                f = open(os.path.join(directorySchema, 'guide.pdf'), 'wb')
                f.write(pdfGruide)
                f.close()

                # CREATE A PDFS FOR ALL SALES TODAY
                for q in querySales:
                    q.end_day(param['session'])

                template = get_template('sale/invoice2.html')
                context = {
                    'query': querySales,
                    'today': today,
                    'icon': f'{settings.MEDIA_URL}logo.png'
                }
                html = template.render(context)
                css_url = os.path.join(settings.BASE_DIR, 'static/lib/bootstrap-4.6.0/css/bootstrap.min.css')
                pdfInvoice = HTML(string=html, base_url=param['uri']).write_pdf(
                    stylesheets=[CSS(css_url)])
                f = open(os.path.join(directorySchema, 'invoices.pdf'), 'wb')
                f.write(pdfInvoice)
                f.close()

                # ACTUALIZAMOS ENVIANDO EL NOMBRE DEL SUSUARIO A QUIEN PERTENCE LA FACTURA Y GUIA DE ENTREGA
                mergeInformation = {
                    'directory': directorySchema,
                    'tenant': param['tenant'],
                    'user': param['usernameGuide'],
                }
                pd = mergerPdf(mergeInformation)
                # return HttpResponse(pd['path'], content_type='application/pdf')
                data['path'] = pd['path']
                return data
            else:
                data['info'] = 'No se encontraron ventas registradas del preventa'
                return data
        except  Exception as e:
            data['error'] = F'ERROR GUIA: {str(e)}'
        return data

    def post(self, request, *args, **kwargs):
        data = {}
        try:
            action = request.POST['action']

            if action == 'search_time':
                # Accion para saber las horas de la primer y ultima venta
                # para la respectiva descarga de la guia
                userId = request.POST['id']
                dateGuide = request.POST['date']

                hours = [[[
                    f'{t.time_joined.hour}:{t.time_joined.minute}:{t.time_joined.second}.{t.time_joined.microsecond}'],
                    t.time_joined.strftime("%I:%M:%S %p")] for t
                    # in Sale.objects.filter(user__id=userId, date_joined='2025-01-14').order_by('time_joined')]
                    in Sale.objects.filter(user__id=userId, date_joined=dateGuide).order_by(
                        'time_joined')]
                data = hours
            elif action == 'apply_credit':
                s = Sale.objects.get(id=request.POST['id'])
                s.applied = True
                s.save()
            elif action == 'download_guides':
                data = []

                if 'startHour' in request.POST and 'endHour' in request.POST:
                    startHour = datetime.strptime(request.POST['startHour'], '%H:%M:%S.%f').time()
                    endHour = datetime.strptime(request.POST['endHour'], '%H:%M:%S.%f').time()

                else:
                    startHour = ''
                    endHour = ''

                # Evalua si reprint esta vacio en caso contrario la cadena la evalua y la vuelve un boleano
                reprint_str = request.POST.get('rePrint')
                reprint_bool = (reprint_str and reprint_str.lower() == 'true')
                param = {
                    'id': request.POST['id'],
                    'usernameGuide': request.POST['usernameGuide'],
                    'tenant': request.tenant.schema_name,
                    'user': request.user,
                    'uri': request.build_absolute_uri(),
                    'session': request.session,
                    'startHour': startHour,
                    'endHour': endHour,
                    'dateGuide': request.POST.get('dateGuide'),  # Mandamos la fecha a la que queremos descargar la guia
                    'rePrint': reprint_bool,
                }

                path = self.guide(param)
                data = path
            elif action == 'search':
                data = []
                start_date = request.POST['start_date']
                end_date = request.POST['end_date']
                queryset = Sale.objects.select_related()
                if len(start_date) and len(end_date) and request.user.is_superuser:
                    queryset = queryset.filter(date_joined__range=[start_date, end_date])
                elif len(start_date) and len(end_date) and not request.user.is_superuser:
                    queryset = queryset.filter(
                        Q(user_id=request.user.id) & Q(date_joined__range=[start_date, end_date]))
                elif not len(start_date) and not len(end_date) and not request.user.is_superuser:
                    queryset = queryset.filter(user_id=request.user.id)

                for i in queryset:
                    data.append(i.toLIST())
            elif action == 'search_products_detail':
                data = []
                query = SaleProduct.objects.select_related('product').filter(sale_id=request.POST['id'])
                saleProduct = query.values(
                    'warehouse__name', 'applied_price', 'price', 'cant', 'subtotal', 'restore',
                    'product__name', 'product__brand__name', 'product__code'
                )

                for sp in saleProduct:
                    warehouse = sp.get('warehouse__name') or ''
                    product = f'{sp["product__code"]} | {sp["product__brand__name"]} {sp["product__name"]}'
                    item = {
                        'warehouse': warehouse,
                        'restore': sp["restore"],
                        'product': product,
                        'applied_price': sp["applied_price"],
                        'price': sp["price"],
                        'cant': sp["cant"],
                        'subtotal': sp["subtotal"],
                    }
                    data.append(item)
            elif action == 'delete':
                sale = Sale.objects.get(id=request.POST['id'])
                # VERIFICAMOS SI EL CLIENTE MANEJA SU INVNETARIO
                company = cache.get(f'cache_{request.tenant.id}')
                controlStock = bool(company)

                if controlStock:
                    set = sale.saleproduct_set.all()
                    warehouse_update = []
                    for s in set:
                        product_warehouse = ProductWarehouse.objects.get(
                            warehouse__is_central=1, product_id=s.product_id)
                        if not s.restore:
                            product_warehouse.stock += s.cant
                        warehouse_update.append(product_warehouse)

                    ProductWarehouse.objects.bulk_update(warehouse_update, ['stock'])
                sale.delete()
            else:
                data['error'] = 'No se ha encontrado el action'
        except Exception as e:
            # print(str(e))
            data['error'] = str(e)
        return JsonResponse(data, safe=False)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['title'] = 'Listado de Ventas'
        context['create_url'] = reverse_lazy('sale_create')
        context['list_url'] = reverse_lazy('sale_list')
        context['entity'] = 'Ventas'
        context['pre_sales'] = User.objects.select_related()
        return context


class SaleCreateView(deviceVerificationMixin, ExistsCompanyMixin, ValidatePermissionRequiredMixin, CreateView):
    model = Sale
    # form_class = ''
    # template_name = ''
    # initial = {'user_commissions': User.objects.all().values_list('username')}
    success_url = reverse_lazy('sale_list')
    url_redirect = success_url
    permission_required = 'add_sale'

    def post(self, request, *args, **kwargs):
        try:
            data = {}
            action = request.POST['action']
            if action == 'search_products':
                data = []
                ids_exclude = json.loads(request.POST['ids'])
                term = request.POST['term'].strip()
                products = Product.objects.filter(Q(stock__gt=0) | Q(is_inventoried=False))
                if len(term):
                    products = products.filter(name__icontains=term)
                for i in products.exclude(id__in=ids_exclude)[0:10]:
                    item = i.toJSON()
                    item['value'] = i.__str__()
                    data.append(item)
            elif action == 'search_products_select2':
                current_user = request.user  # 💡NUEVA VARIABLE CLAVE: Obtener el usuario actual
                data = []
                ids_exclude = json.loads(request.POST['ids'])
                term = request.POST['term'].strip()

                # Si el término es muy corto, no buscar
                if len(term) < 3:
                    return JsonResponse(data, safe=False)
                else:
                    data.append({'id': term, 'text': term})
                    # Verificar la opcion de llevar el control del stock de la empresa
                    # company = cache.get(f'cache_{request.tenant.id}')
                    # controlStock = bool(company)
                    print(request.tenant)
                    controlStock = bool(COMPANY.get(f'{request.tenant}').get('control_stock'))
                    print(controlStock)

                    if controlStock:
                        # product_warehouse = ProductWarehouse.objects.filter(
                        #     Q(warehouse__is_central=1) & Q(warehouse__status=1) & Q(stock__gt=0)).filter(
                        #     Q(product__name__icontains=term) | Q(product__code__icontains=term) &
                        #     Q(product__is_inventoried=True)).exclude(product_id__in=ids_exclude)[0:10]

                        # Filtro para la búsqueda en ProductWarehouse
                        queryset = ProductWarehouse.objects.select_related('product').filter(
                            # 1. RESTRICCIÓN DE ALMACÉN: El almacén debe estar asignado al usuario actual
                            Q(warehouse__user=current_user) &
                            Q(warehouse__status=1) &
                            Q(stock__gt=0)
                        ).filter(
                            # 3. Restricción de búsqueda de producto
                            Q(product__name__icontains=term) | Q(product__brand__name__icontains=term) | Q(
                                product__code__icontains=term)
                        ).filter(
                            # 4. Restricción de inventariado
                            product__is_inventoried=True
                            # ).exclude(product_id__in=ids_exclude).distinct()[:10]
                        ).exclude(product_id__in=ids_exclude)

                        # 3. Usamos values() para seleccionar solo los campos necesarios y evitar traer el objeto completo
                        #    Renombramos campos con F() para que coincidan en ambos casos (controlStock y no)
                        products_data = queryset.values(
                            'product_id', 'stock', 'product__brand__name', 'product__is_inventoried',
                            'product__tax', 'warehouse_id', 'warehouse__name',
                            name=F('product__name'), code=F('product__code'), udm=F('product__udm'),
                            pvp=F('product__pvp'), pvp2=F('product__pvp2'), pvp3=F('product__pvp3'))[:10]
                    else:
                        queryset = Product.objects.select_related('name').filter(
                            Q(name__icontains=term) | Q(brand__name__icontains=term) | Q(
                                code__icontains=term)).exclude(id__in=ids_exclude)[0:10]
                        # Hacemos lo mismo para el caso sin control de stock
                        products_data = queryset.values(
                            'id', 'stock', 'name', 'code', 'udm', 'pvp', 'pvp2', 'pvp3', 'brand__name',
                            'tax', 'is_inventoried'
                        )[:10]

                    for p in products_data:
                        # if controlStock:
                        #     item = i.product.toJSON()
                        #     item['pvp_list'] = {'pvp': i.product.pvp, 'pvp2': i.product.pvp2, 'pvp3': i.product.pvp3}
                        # else:
                        #     item = i.toJSON()
                        #     item['pvp_list'] = {'pvp': i.pvp, 'pvp2': i.pvp2, 'pvp3': i.pvp3}
                        # item['text'] = i.__str__()
                        # item['stock'] = i.stock
                        # item['control_stock'] = controlStock
                        # data.append(item)

                        # El ID del producto es 'product_id' en el primer caso y 'id' en el segundo
                        product_id = p.get('product_id') or p.get('id')
                        stock = p.get('stock')

                        # Obtenemos la lista de UDM una sola vez si es necesario
                        udm_display = dict(Product.UDM_CHOICE).get(p['udm'], p['udm'])
                        brand = p.get('brand__name') or p.get('product__brand__name')
                        brand_name = brand if brand is not None else ''
                        tax = p.get('tax') or p.get('product__tax')
                        warehouse_id = p.get('warehouse_id') or ''
                        warehouse_name = p.get('warehouse__name') or ''
                        is_inventoried = p.get('product__is_inventoried') or p.get('is_inventoried')
                        text = f"{p['code']} | {brand_name} {p['name']} {udm_display}"

                        item = {
                            'id': product_id,
                            'text': text,
                            'full_name': text,
                            'restore': False,
                            'warehouse_name': warehouse_name,
                            'warehouse_id': warehouse_id,
                            'stock': f'{stock}',
                            'control_stock': controlStock,
                            'is_inventoried': is_inventoried,
                            'tax': tax,
                            'pvp': p["pvp"],
                            'pvp_list': {
                                'pvp': f'{p["pvp"]}',
                                'pvp2': f'{p["pvp2"]}',
                                'pvp3': f'{p["pvp3"]}'
                            },
                        }
                        data.append(item)
            elif action == 'add_map':
                with transaction.atomic():
                    products = json.loads(request.POST['products'])

                    sale = Sale()
                    sale.user_id = request.user.id
                    sale.user_commissions = request.user.username
                    sale.purchase_order = request.POST['purchase_order']
                    sale.client_id = int(request.POST['client'])
                    sale.subtotal_exempt = float(request.POST['subtotal_exempt'])
                    sale.discount = float(request.POST['discount'])
                    sale.save()
                    for i in products:
                        detail = SaleProduct()
                        detail.sale_id = sale.id
                        detail.product_id = int(i['id'])
                        detail.cant = int(i['cant'])
                        detail.price = float(i['pvp'])
                        detail.subtotal = detail.cant * detail.price
                        detail.save()
                        if detail.product.is_inventoried:
                            detail.product.stock -= detail.cant
                            detail.product.save()

                    sale.calculate_invoice()
                    data = {'id': sale.id}
            elif action == 'add':
                with transaction.atomic():
                    details = json.loads(request.POST['details'])
                    products = json.loads(request.POST['products'])
                    controlStock = bool(COMPANY.get(f'{request.tenant}').get('control_stock'))

                    now = datetime.now()
                    today = str(now.date())
                    exist = Sale.objects.filter(Q(date_joined=today) & Q(client_id=request.POST['client'])).exists()
                    if exist:
                        data['error'] = 'El cliente ya cuenta con una factura, favor de modificar la actual'
                    else:
                        sale = Sale()
                        sale.user_id = request.user.id
                        sale.user_commissions = request.POST['user_com']
                        sale.purchase_order = request.POST['purchase_order']
                        sale.client_id = int(request.POST['client'])
                        if request.POST['payment'] == 'credit':
                            sale.payment = request.POST['payment']
                            sale.days = request.POST['days']
                            sale.end = request.POST['end']
                        else:
                            sale.payment = request.POST['payment']
                        sale.subtotal_exempt = float(details['subtotal_exempt'])
                        sale.discount = float(details['discount'])
                        sale.save()

                        sale_product_create = []
                        warehouse_update = []

                        if controlStock:
                            # 1. Preparación: Extraer los IDs necesarios del listado de productos.
                            product_ids = [int(p['id']) for p in products]
                            warehouse_ids = [int(p['warehouse_id']) for p in products]

                            # 2. Consulta Única: Obtener todos los ProductWarehouse relevantes de una sola vez.
                            product_warehouses = ProductWarehouse.objects.filter(
                                product_id__in=product_ids,
                                warehouse_id__in=warehouse_ids
                            )

                            # 3. Mapeo para Acceso Rápido: Crear un diccionario para búsquedas instantáneas.
                            # La clave será una tupla (product_id, warehouse_id) para una identificación única.
                            pw_map = {
                                (pw.product_id, pw.warehouse_id): pw for pw in product_warehouses
                            }

                        for p in products:
                            sp = SaleProduct(
                                sale_id=sale.id,
                                product_id=int(p['id']),
                                warehouse_id=int(p['warehouse_id']) if p['warehouse_id'] else None,
                                cant=int(p['cant']),
                                price=float(p['pvp']),
                                subtotal=float(p['subtotal']),
                                applied_price=str(p['applied_price'])
                            )
                            sale_product_create.append(sp)

                            if controlStock:
                                # Búsqueda en el diccionario (extremadamente rápida, sin acceso a BD)
                                product_warehouse = pw_map.get((int(p['id']), int(p['warehouse_id'])))

                                if product_warehouse:
                                    # Actualizamos el stock del objeto en memoria
                                    product_warehouse.stock -= int(p['cant'])
                                    warehouse_update.append(product_warehouse)

                            # if sale.company.control_stock:
                            #     # Buscamos el porducto a actualiza en la bodega correspondiente
                            #     product_warehouse = ProductWarehouse.objects.filter(
                            #         warehouse__is_central=1, product_id=int(p['id'])).first()
                            #     # Actualizamos el stock de la bdoega CENTRAL
                            #     product_warehouse.stock -= p['cant']
                            #     warehouse_update.append(product_warehouse)

                        # for i in products:
                        #     detail = SaleProduct()
                        #     detail.sale_id = sale.id
                        #     detail.product_id = int(i['id'])
                        #     detail.cant = int(i['cant'])
                        #     detail.price = float(i['pvp'])
                        #     detail.subtotal = detail.cant * detail.price
                        #     detail.save()
                        #     if detail.product.is_inventoried:
                        #         detail.product.stock -= detail.cant
                        #         detail.product.save()

                        # Agregamos el detalle de la venta
                        SaleProduct.objects.bulk_create(sale_product_create)
                        if controlStock:
                            # Actualizamos los porductos vendidos en la bodega central
                            ProductWarehouse.objects.bulk_update(warehouse_update, ['stock'])
                        sale.calculate_invoice()

                        # if request.POST['coords'] != 'false':
                        #     # PARTE PARA GUARDAR LA GEOLOCALIZACION DEL CLIENTE
                        #     if request.POST['lat'] != ' ' and request.POST['lng'] != ' ':
                        #         sale.client.lat = request.POST['lat']
                        #         sale.client.lng = request.POST['lng']
                        #         sale.client.save()
                        data = {'id': sale.id}
            elif action == 'search_if_exits_client':
                now = datetime.now()
                today = str(now.date())
                exists = Sale.objects.filter(Q(date_joined=today) & Q(client_id=request.POST['id_client'])).exists()
                if exists:
                    data['exists'] = True
                    data['success_url'] = self.success_url
                else:
                    data['exists'] = False
            elif action == 'search_client':
                data = []
                today = datetime.today().strftime('%A')[:3].lower()
                # if request.user.is_superuser:
                query = Client.objects.select_related().filter(is_active=True)
                # else:
                #     query = Client.objects.select_related().filter(Q(is_active=True) & Q(user_id=request.user.id))

                if today == 'mon':
                    queryFilter = query.filter(Q(frequent=True) | Q(mon=True))
                elif today == 'tue':
                    queryFilter = query.filter(Q(frequent=True) | Q(tue=True))
                elif today == 'wed':
                    queryFilter = query.filter(Q(frequent=True) | Q(wed=True))
                elif today == 'thu':
                    queryFilter = query.filter(Q(frequent=True) | Q(thu=True))
                elif today == 'fri':
                    queryFilter = query.filter(Q(frequent=True) | Q(fri=True))
                elif today == 'sat':
                    queryFilter = query.filter(Q(frequent=True) | Q(sat=True))
                else:
                    queryFilter = query

                term = request.POST['term']
                clients = queryFilter.filter(
                    Q(names__icontains=term) | Q(dni__icontains=term))[0:10]
                for i in clients:
                    item = i.toJSON()
                    item['text'] = i.get_full_name()
                    data.append(item)
            elif action == 'create_client':
                with transaction.atomic():
                    form = ClientForm(request.POST)
                    data = form.save()
            else:
                data['error'] = 'Ha ocurrido un error con el action'
        except Exception as e:
            print(str(e))
            data['error'] = str(e)
        return JsonResponse(data, safe=False)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['title'] = 'Crear venta'
        context['entity'] = 'Ventas'
        context['list_url'] = self.success_url
        context['action'] = 'add'
        context['products'] = []
        id = self.request.user.id
        form = ClientForm(initial={'user': User.objects.get(id=id)})
        # form.fields['user'].widget.attrs['hidden'] = True
        context['frmClient'] = form
        return context


class SaleUpdateView(ExistsCompanyMixin, ValidatePermissionRequiredMixin, UpdateView):
    model = Sale
    # form_class = ''
    # template_name = ''
    success_url = reverse_lazy('sale_list')
    url_redirect = success_url
    permission_required = 'change_sale'

    def get_form(self, form_class=None):
        module = self.request.path.split('/')[3]
        if module == 'update':
            instance = self.get_object()
            if 'Sec-Ch-Ua-Mobile' in self.request.headers:
                if self.request.headers['Sec-Ch-Ua-Mobile'] == '?1':
                    form = SaleMovilForm(instance=instance)
                    form.fields['client'].queryset = Client.objects.filter(id=instance.client.id)
                    # self.fields['user_com'].required = False
                    self.template_name = 'sale/createmovil.V2.html'
                    # self.template_name = 'sale/createmovil2.html'
                elif self.request.headers['Sec-Ch-Ua-Mobile'] == '?0':
                    form = SaleForm(instance=instance)
                    form.fields['client'].queryset = Client.objects.filter(id=instance.client.id)
                    # self.fields['user_com'].required = False
                    self.template_name = 'sale/create.html'
                return form

    def get_details_product(self):
        data = []
        sale = self.get_object()
        for i in sale.saleproduct_set.all():
            item = i.product.toJSON()
            # if i.restore:
            #     item['cant'] = 1
            # else:
            #     item['cant'] = i.cant
            item['subtotal'] = f'{i.subtotal:.2f}'
            item['restore'] = i.restore
            item['warehouse_id'] = i.warehouse.id if i.warehouse else None
            item['initial_restore'] = i.restore
            item['initial_amount'] = i.cant
            item['applied_price'] = i.applied_price
            item['cant'] = i.cant
            item['pvp_list'] = {'pvp': item['pvp'], 'pvp2': item['pvp2'], 'pvp3': item['pvp3']}
            item['before'] = True
            data.append(item)
        return json.dumps(data)

    def post(self, request, *args, **kwargs):
        data = {}
        try:
            action = request.POST['action']
            if action == 'search_products':
                data = []
                ids_exclude = json.loads(request.POST['ids'])
                term = request.POST['term'].strip()
                products = Product.objects.filter(Q(stock__gt=0) | Q(is_inventoried=False))
                if len(term):
                    products = products.filter(name__icontains=term)
                for i in products.exclude(id__in=ids_exclude)[0:10]:
                    item = i.toJSON()
                    item['value'] = i.__str__()
                    data.append(item)
            elif action == 'search_products_select2':
                current_user = request.user  # 💡NUEVA VARIABLE CLAVE: Obtener el usuario actual
                data = []
                ids_exclude = json.loads(request.POST['ids'])
                term = request.POST['term'].strip()

                # Si el término es muy corto, no buscar
                if len(term) < 3:
                    return JsonResponse(data, safe=False)
                else:
                    data.append({'id': term, 'text': term})
                    # Verificar la opcion de llevar el control del stock de la empresa
                    # company = cache.get(f'cache_{request.tenant.id}')
                    # controlStock = bool(company)
                    controlStock = bool(COMPANY.get(f'{request.tenant}').get('control_stock'))

                    if controlStock:
                        # product_warehouse = ProductWarehouse.objects.filter(
                        #     Q(warehouse__is_central=1) & Q(warehouse__status=1) & Q(stock__gt=0)).filter(
                        #     Q(product__name__icontains=term) | Q(product__code__icontains=term) &
                        #     Q(product__is_inventoried=True)).exclude(product_id__in=ids_exclude)[0:10]

                        # Filtro para la búsqueda en ProductWarehouse
                        queryset = ProductWarehouse.objects.select_related('product').filter(
                            # 1. RESTRICCIÓN DE ALMACÉN: El almacén debe estar asignado al usuario actual
                            Q(warehouse__user=current_user) &
                            Q(warehouse__status=1) &
                            Q(stock__gt=0)
                        ).filter(
                            # 3. Restricción de búsqueda de producto
                            Q(product__name__icontains=term) | Q(product__brand__name__icontains=term) | Q(
                                product__code__icontains=term)
                        ).filter(
                            # 4. Restricción de inventariado
                            product__is_inventoried=True
                            # ).exclude(product_id__in=ids_exclude).distinct()[:10]
                        ).exclude(product_id__in=ids_exclude)

                        # 3. Usamos values() para seleccionar solo los campos necesarios y evitar traer el objeto completo
                        #    Renombramos campos con F() para que coincidan en ambos casos (controlStock y no)
                        products_data = queryset.values(
                            'product_id', 'stock', 'product__brand__name', 'product__is_inventoried',
                            'product__tax', 'warehouse_id', 'warehouse__name',
                            name=F('product__name'), code=F('product__code'), udm=F('product__udm'),
                            pvp=F('product__pvp'), pvp2=F('product__pvp2'), pvp3=F('product__pvp3'))[:10]
                    else:
                        queryset = Product.objects.select_related('name').filter(
                            Q(name__icontains=term) | Q(brand__name__icontains=term) | Q(
                                code__icontains=term)).exclude(id__in=ids_exclude)[0:10]
                        # Hacemos lo mismo para el caso sin control de stock
                        products_data = queryset.values(
                            'id', 'stock', 'name', 'code', 'udm', 'pvp', 'pvp2', 'pvp3', 'brand__name',
                            'tax', 'is_inventoried'
                        )[:10]

                    for p in products_data:
                        # El ID del producto es 'product_id' en el primer caso y 'id' en el segundo
                        product_id = p.get('product_id') or p.get('id')
                        stock = p.get('stock')

                        # Obtenemos la lista de UDM una sola vez si es necesario
                        udm_display = dict(Product.UDM_CHOICE).get(p['udm'], p['udm'])
                        brand = p.get('brand__name') or p.get('product__brand__name')
                        brand_name = brand if brand is not None else ''
                        tax = p.get('tax') or p.get('product__tax')
                        warehouse_id = p.get('warehouse_id') or ''
                        warehouse_name = p.get('warehouse__name') or ''
                        is_inventoried = p.get('product__is_inventoried') or p.get('is_inventoried')
                        text = f"{p['code']} | {brand_name} {p['name']} {udm_display}"

                        item = {
                            'id': product_id,
                            'text': text,
                            'full_name': text,
                            'restore': False,
                            'warehouse_name': warehouse_name,
                            'warehouse_id': warehouse_id,
                            'stock': f'{stock}',
                            'control_stock': controlStock,
                            'is_inventoried': is_inventoried,
                            'tax': tax,
                            'pvp': p["pvp"],
                            'pvp_list': {
                                'pvp': f'{p["pvp"]}',
                                'pvp2': f'{p["pvp2"]}',
                                'pvp3': f'{p["pvp3"]}'
                            },
                        }
                        data.append(item)
            # elif action == 'search_products_select2':
            #     data = []
            #     ids_exclude = json.loads(request.POST['ids'])
            #     term = request.POST['term'].strip()
            #     data.append({'id': term, 'text': term})
            #     # Verificar la opcion de llevar el control del stock de la empresa
            #     company = cache.get(f'cache_{request.tenant.id}')
            #     controlStock = bool(company)
            #
            #     if controlStock:
            #         product_warehouse = ProductWarehouse.objects.filter(
            #             Q(warehouse__is_central=1) & Q(warehouse__status=1) & Q(stock__gt=0)).filter(
            #             Q(product__name__icontains=term) | Q(product__code__icontains=term) &
            #             Q(product__is_inventoried=True)).exclude(product_id__in=ids_exclude)[0:10]
            #     else:
            #         product_warehouse = Product.objects.filter(
            #             Q(name__icontains=term) | Q(code__icontains=term))
            #
            #     for i in product_warehouse:
            #         if controlStock:
            #             item = i.product.toJSON()
            #         else:
            #             item = i.toJSON()
            #         item['text'] = i.__str__()
            #         item['stock'] = i.stock
            #         item['pvp_list'] = {'pvp': i.pvp, 'pvp2': i.pvp2, 'pvp3': i.pvp3}
            #         item['control_stock'] = controlStock
            #         data.append(item)
            elif action == 'edit':
                with transaction.atomic():
                    details = json.loads(request.POST['details'])
                    products = json.loads(request.POST['products'])
                    products_delete = json.loads(request.POST['products_delete'])
                    # Comprobamso si llevamos el control del stock
                    controlStock = bool(COMPANY.get(f'{request.tenant}').get('control_stock'))

                    # Unificamos ambas listas para poder hacer una sola actualizacion masiva
                    totalProducts = products + products_delete

                    sale = self.get_object()
                    sale.user_commissions = request.POST['user_com']
                    # sale.date_joined = request.POST['date_joined']
                    sale.client_id = int(request.POST['client'])
                    if request.POST['payment'] == 'credit':
                        sale.payment = request.POST['payment']
                        sale.days = request.POST['days']
                        sale.end = request.POST['end']
                    else:
                        sale.payment = request.POST['payment']
                    # sale.iva = float(request.POST['iva'])
                    sale.subtotal_exempt = float(details['subtotal_exempt'])
                    sale.discount = float(details['discount'])
                    sale.save()

                    # Eliminamos de la tabla los productos anteriormente agregados
                    sale.saleproduct_set.all().delete()
                    listProductId = []  # Lista que obtendra los id de los productos ingresados
                    # pr = [pr.get('id') for pr in products_review]

                    sale_product_create = []
                    warehouse_update = []

                    for p in totalProducts:
                        restore = bool(p['restore'])  # Fue devuelto si o no

                        # Si es True se toma como devolucion y se agrega a cantidad en 0 para que no se tome encuenta
                        # al calcular la factura
                        if restore:
                            subtotal = 0.00
                        else:
                            subtotal = float(p['subtotal'])

                        # Agreamos los items al detalle de la venta
                        # Si el producto cuenta con un delete no se insertara
                        if 'delete' not in p:
                            saleproduct = SaleProduct(
                                sale_id=sale.id,
                                product_id=int(p['id']),
                                warehouse_id=int(p['warehouse_id']) if p['warehouse_id'] else None,
                                restore=bool(p['restore']),
                                cant=int(p['cant']),
                                price=float(p['pvp']),
                                subtotal=subtotal,
                                applied_price=str(p['applied_price'])
                            )
                            sale_product_create.append(saleproduct)

                        if controlStock:
                            # Buscamos el porducto a actualiza en la bodega correspondiente
                            # product_warehouse = ProductWarehouse.objects.filter(
                            #     warehouse__is_central=1, product_id=int(p['id'])).first()
                            # Se buscara los productos conforme el id de la bodega de la cual
                            # se estan facturando
                            product_warehouse = ProductWarehouse.objects.filter(
                                warehouse_id=int(p['warehouse_id']), product_id=int(p['id'])).first()

                            if 'delete' in p:
                                product_warehouse.stock += p['cant']
                            else:
                                # En caso que el producto actual es NUEVO, le restamos la cantidad actual
                                if 'before' not in p:
                                    product_warehouse.stock -= p['cant']
                                else:
                                    # Verificamos si es devolucion
                                    # si anteriormente fue facturado y se devolvio se suma al inventario
                                    # De lo contrario se le resta
                                    if restore:
                                        product_warehouse.stock += p['cant']
                                    else:
                                        if bool(p['initial_restore']):
                                            product_warehouse.stock -= p['cant']
                                        else:
                                            if 'initial_amount' in p:
                                                # SI fue modificado le restamos el valor anterior y le sumamos la cantidad actual
                                                product_warehouse.stock = (product_warehouse.stock + int(
                                                    p['initial_amount'])) - p['cant']
                            warehouse_update.append(product_warehouse)

                    SaleProduct.objects.bulk_create(sale_product_create)
                    if controlStock:
                        ProductWarehouse.objects.bulk_update(warehouse_update, ['stock'])

                    # for p in products:
                    #     detail = SaleProduct()
                    #     detail.sale_id = sale.id
                    #     detail.product_id = int(p['id'])
                    #     detail.restore = bool(p['restore'])
                    #     # Si es True se toma como devolucion y se agrega a cantidad en 0 para que no se tome encuenta
                    #     # al calcular la factura
                    #     if detail.restore:
                    #         detail.cant = 0
                    #     else:
                    #         detail.cant = int(p['cant'])
                    #     detail.price = float(p['pvp'])
                    #     detail.subtotal = detail.cant * detail.price
                    #     detail.save()
                    #     if detail.product.is_inventoried:
                    #         if p['id'] in pr:
                    #             # print('indice existe: ', indice)
                    #             indice = pr.index(p['id'])
                    #             # Validamos si antetiormente fue devolucion
                    #             if detail.restore:
                    #                 detail.product.stock += products_review[indice]['cant']
                    #             else:
                    #                 if bool(products_review[indice]['restore']):
                    #                     detail.product.stock -= p['cant']
                    #                 else:
                    #                     detail.product.stock = (detail.product.stock + products_review[indice][
                    #                         'cant']) - p['cant']
                    #             detail.product.save()
                    #         else:
                    #             detail.product.stock -= p['cant']
                    #             detail.product.save()
                    #     listProductId.append(p['id'])

                    # if len(pr) != 0:
                    #     for i in pr:
                    #         if i not in listProductId:
                    #             indice = pr.index(i)
                    #             # print('indice no existe: ', indice)
                    #             # print('No existe: ', i)
                    #             if bool(products_review[indice]['restore']) == False:
                    #                 detail.product_id = int(i)
                    #                 detail.product.stock = detail.product.stock + products_review[indice]['cant']
                    #                 detail.product.save()

                    sale.calculate_invoice()
                    data = {'id': sale.id}
                data = {'id': sale.id}
            elif action == 'search_client':
                data = []
                term = request.POST['term']
                clients = Client.objects.filter(
                    Q(names__icontains=term) | Q(dni__icontains=term))[0:10]
                for i in clients:
                    item = i.toJSON()
                    item['text'] = i.get_full_name()
                    data.append(item)
            elif action == 'create_client':
                with transaction.atomic():
                    form = ClientForm(request.POST)
                    data = form.save()
            else:
                data['error'] = 'No ha ingresado a ninguna opción'
        except Exception as e:
            data['error'] = str(e)
        return JsonResponse(data, safe=False)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['title'] = 'Edición de una Venta'
        context['entity'] = 'Ventas'
        context['list_url'] = self.success_url
        context['action'] = 'edit'
        context['products'] = self.get_details_product()
        context['frmClient'] = ClientForm()
        return context


class SaleInvoicePdfView(LoginRequiredMixin, View):

    def get(self, request, *args, **kwargs):
        try:
            # tenantName = 'disam'
            tenantName = request.tenant.name
            templateName = tenantName + '.html'

            sale = Sale.objects.get(pk=self.kwargs['pk'])
            countSales = sale.saleproduct_set.all().count()
            printer = request.user.printer

            if tenantName in personalized_invoice:
                template = get_template('sale/' + templateName)
                saleLines = sale.saleproduct_set.all().count()
                lines = personalized_invoice[tenantName]
                jump = (lines - saleLines) + 1
                listJump = [i for i in range(jump)]
            else:
                listJump = []
                if printer == '80':
                    template = get_template(f'sale/invoice{printer}mm.html')
                elif printer == '58':
                    template = get_template(f'sale/invoice{printer}mm.html')
                else:
                    template = get_template('sale/invoice.html')
            context = {
                'sale': sale,
                'icon': f'{settings.MEDIA_URL}logo.png',
                'jump': listJump,
                'h': 150 + (countSales * 14)
            }

            html = template.render(context)
            css_url = os.path.join(settings.BASE_DIR, 'static/lib/bootstrap-4.6.0/css/bootstrap.min.css')

            if printer == '80' or printer == '58':
                # Linea de codigo para imprimir en 80mm y 58mm
                pdf = HTML(string=html, base_url=request.build_absolute_uri())
                result = pdf.write_pdf(encoding='utf-8')
            else:
                result = HTML(string=html, base_url=request.build_absolute_uri()).write_pdf(stylesheets=[CSS(css_url)])
            return HttpResponse(result, content_type='application/pdf')
        except Exception as e:
            print(e)
        return HttpResponseRedirect(reverse_lazy('sale_list'))

# class SaleInvoiceGuidesPdfView(LoginRequiredMixin, View):
#
#     def post(self, request, *args, **kwargs):
#         try:
#             print(request.POST['id'])
#             data = {}
#             dirname = os.path.join(settings.MEDIA_ROOT, 'merger')
#             directorySchema = os.path.join(dirname, request.tenant.schema_name)
#             if not os.path.isdir(directorySchema):
#                 os.mkdir(directorySchema)
#             now = datetime.now()
#             user = request.user
#             today = str(now.date())
#             hour = f'{now.hour} : {now.minute}'
#             # today = '2023-09-08'
#             id = request.POST['id']
#
#             if id == 0:
#                 # COLLECT ALL THE SALES OF THE DAY
#                 detailProducts = SaleProduct.objects.filter(Q(sale__date_joined=today) & Q(endofday__exact=False)) \
#                     .values('product__name', 'price').annotate(cant=Sum('cant')).annotate(subtotal=Sum('subtotal'))
#             else:
#                 # COLLECT ALL THE SALES FOR ESPESIFIC USER
#                 detailProducts = SaleProduct.objects.filter(
#                     Q(sale__date_joined=today) & Q(sale__user_id=id) & Q(endofday__exact=False)) \
#                     .values('product__name', 'price').annotate(cant=Sum('cant')).annotate(subtotal=Sum('subtotal'))
#
#             print(detailProducts)
#             if detailProducts.count() != 0:
#                 # CALCULATE INVOICE
#                 subtotal = 0.00
#                 totalProducts = 0
#                 for det in detailProducts:
#                     subtotal += float(det['subtotal'])
#                     totalProducts += det['cant']
#                 ivaCalculado = subtotal * 0.15
#                 totalInvoice = subtotal + ivaCalculado
#                 calculate = {'subtotal': subtotal, 'iva': 0.15, 'total_iva': ivaCalculado, 'total': totalInvoice,
#                              'all_product': totalProducts}
#
#                 # CREATE A PDF FOR THE GUIDE TO DAY
#                 template = get_template('sale/guide.html')
#                 context = {
#                     'user': user,
#                     'products': detailProducts,
#                     'calculate': calculate,
#                     'company': Company.objects.first(),
#                     'today': today,
#                     'hour': hour,
#                     'icon': f'{settings.MEDIA_URL}logo.png'
#                 }
#                 html = template.render(context)
#                 css_url = os.path.join(settings.BASE_DIR, 'static/lib/bootstrap-4.6.0/css/bootstrap.min.css')
#                 pdfGruide = HTML(string=html, base_url=request.build_absolute_uri()).write_pdf(
#                     stylesheets=[CSS(css_url)])
#                 f = open(os.path.join(directorySchema, 'guide.pdf'), 'wb')
#                 f.write(pdfGruide)
#                 f.close()
#
#                 # CREATE A PDFS FOR ALL SALES TO DAY
#                 if id == 0:
#                     # COLLECT ALL THE SALES OF THE DAY
#                     query = Sale.objects.filter(
#                         Q(date_joined=today) & Q(user__presale=True) & Q(saleproduct__endofday=False))
#                 else:
#                     query = Sale.objects.filter(
#                         Q(date_joined=today) & Q(user_id=id) & Q(saleproduct__endofday=False))
#
#                 for q in query:
#                     s = q.saleproduct_set.all()
#                     for i in s:
#                         i.end_day()
#
#                 template = get_template('sale/invoice2.html')
#                 context = {
#                     'query': query,
#                     'today': today,
#                     'icon': f'{settings.MEDIA_URL}logo.png'
#                 }
#                 html = template.render(context)
#                 css_url = os.path.join(settings.BASE_DIR, 'static/lib/bootstrap-4.6.0/css/bootstrap.min.css')
#                 pdfInvoice = HTML(string=html, base_url=request.build_absolute_uri()).write_pdf(
#                     stylesheets=[CSS(css_url)])
#                 f = open(os.path.join(directorySchema, 'invoices.pdf'), 'wb')
#                 f.write(pdfInvoice)
#                 f.close()
#                 pd = mergerPdf(directorySchema, request.tenant.schema_name)
#                 # return HttpResponse(pd['path'], content_type='application/pdf')
#                 return JsonResponse(pd['path'], safe=False)
#             data['info'] = 'No se encontraron ventas de hoy'
#             return JsonResponse(data, safe=False)
#         except:
#             pass
#         return HttpResponseRedirect(reverse_lazy('sale_list'))
