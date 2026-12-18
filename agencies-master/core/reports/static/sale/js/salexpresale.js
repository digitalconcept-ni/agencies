var input_daterange;
$(function () {

    input_daterange = $('input[name="date_range_2"]');
    let currentReport = null;

    input_daterange
        .daterangepicker({
            language: 'auto',
            startDate: new Date(),
            locale: {
                format: 'YYYY-MM-DD',
                applyLabel: '<i class="fas fa-chart-pie"></i> Aplicar',
                cancelLabel: '<i class="fas fa-times"></i> Cancelar',
            },
        })


    $('#btnSearchSalesxPresaleInfo').on('click', function () {
        var selector = $('#selectPreSales2').val();
        var busqueda = $('#item_type').val();

        if (selector.length === 0) {
            message_info({'Error de seleccion': 'Favor de seleccionar el usuario'})
        } else {
            var parameters = {
                'action': 'search_sale_presale',
                'presale': selector,
                'item_type': busqueda,
                'start_date': input_daterange.data('daterangepicker').startDate.format('YYYY-MM-DD'),
                'end_date': input_daterange.data('daterangepicker').endDate.format('YYYY-MM-DD'),
            };

            $.ajax({
                url: window.location.pathname,
                type: 'POST',
                data: parameters,
                dataType: 'json',
                dataSrc: "",
                headers: {
                    'X-CSRFToken': csrftoken
                },
            }).done(function (response) {
                if (response.error) {
                    message_error(response.error);
                    return;
                }

                // 1. Pintar el resumen (summary) en las tarjetas
                const s = response.summary;
                $('#lbl-presale').text(response.presale_name);
                $('#lbl-total-cant').text(s.total_cant);
                $('#lbl-total-money').text('C$ ' + parseFloat(s.total_money).toFixed(2));
                $('#lbl-pct').text(s.commission_pct);
                $('#lbl-commission').text('C$ ' + parseFloat(s.commission_amount).toFixed(2));
                $('#commission-summary').removeClass('d-none');
                $('#btn-copy-send-whp').removeClass('d-none');

                // 2. Pintar el detalle (items) en DataTables
                $('#data').DataTable({
                    destroy: true,
                    responsive: true,
                    autoWidth: false,
                    data: response.items,
                    columns: [
                        {data: 'nro'},
                        {data: 'category'},
                        {data: 'brand'},
                        {data: 'product'},
                        {data: 'item_type'},
                        {data: 'cant'},
                        {data: 'total_money'},
                    ],
                    columnDefs: [
                        {
                            targets: [0, 4, 5],
                            className: 'text-center',
                        },
                        {
                            // Badge visual para diferenciar Servicio vs Producto
                            targets: [4],
                            orderable: false,
                            render: function (data) {
                                if (data === 'SERVICE') {
                                    return '<span class="badge bg-info text-dark">Servicio</span>';
                                }
                                return '<span class="badge bg-primary">Producto</span>';
                            },
                        },
                        {
                            // Formato de moneda alineado a la derecha
                            targets: [6],
                            className: 'text-end fw-bold',
                            render: function (data) {
                                return 'C$ ' + parseFloat(data).toFixed(2);
                            },
                        },
                    ],
                });


                currentReport = response;
                buildCommissionMessage(currentReport);
                updateSummaryCards(response);
                renderPendingCredits(response.pending_credits);
                renderPaymentsBreakdown(response.payments, response.summary.total_money);
            }).fail(function (jqXHR, textStatus, errorThrown) {
                alert(textStatus + ': ' + errorThrown);
            });


            // let config = [{
            //     targets: [-1, -2, -3],
            //     class: 'text-center',
            //     orderable: false,
            //     // render: function (data, type, row) {
            //     //     return 'C$' + parseFloat(data).toFixed(2);
            //     // }
            // },]
            // let data = {
            //     'data': parameters,
            //     'inserInto': 'rowData',
            //     'th': ['Nro', 'Categoria', 'Marca', 'Producto', 'Tipo de item', 'Cantidad', 'Total'],
            //     'table': 'data',
            //     'config': config,
            //     'modal': false,
            // }
            // drawTables(data);

        }
    })

    $('#export-executive-pdf').on('click', function () {
        const selector = $('#selectPreSales2').val() || '';
        const busqueda = $('#item_type').val() || 'ALL';

        if (selector.length === 0) {
            message_info({'Error de seleccion': 'Favor de seleccionar el usuario'});
            return;
        }

        const startDate = input_daterange.data('daterangepicker').startDate.format('YYYY-MM-DD');
        const endDate = input_daterange.data('daterangepicker').endDate.format('YYYY-MM-DD');

        const formData = new FormData();
        formData.append('action', 'search_sale_presale');
        formData.append('presale', selector);
        formData.append('sales_mode', busqueda);
        formData.append('start_date', startDate);
        formData.append('end_date', endDate);
        formData.append('include_detail', 'true');

        // Deshabilitar botón mientras WeasyPrint genera el PDF
        const $btn = $(this).prop('disabled', true);

        fetch(window.location.pathname, {
            url: window.location.pathname,
            type: 'POST',
            dataSrc: "",
            method: 'POST',
            headers: {
                'X-CSRFToken': csrftoken
            },
            body: formData,
        })
            .then(async (response) => {
                const contentType = response.headers.get('content-type') || '';

                // Si el backend devolvió un error en JSON (try/except de tu vista)
                if (contentType.includes('application/json')) {
                    const errData = await response.json();
                    throw new Error(errData.error || 'Ocurrió un error al generar el reporte.');
                }

                if (!response.ok) {
                    throw new Error('No se pudo generar el PDF en el servidor.');
                }

                // Extraer nombre de archivo si viene en Content-Disposition
                const disposition = response.headers.get('content-disposition') || '';
                const match = disposition.match(/filename="?([^"]+)"?/);
                const filename = match ? match[1] : `Reporte_${startDate}_a_${endDate}.pdf`;

                const blob = await response.blob();
                return {blob, filename};
            })
            .then(({blob, filename}) => {
                const blobUrl = URL.createObjectURL(blob);

                // Opción A: Descarga directa (la más confiable en móviles, nunca la bloquean)
                const a = document.createElement('a');
                a.href = blobUrl;
                a.download = filename;
                document.body.appendChild(a);
                a.click();
                a.remove();

                // Liberar memoria después de unos segundos
                setTimeout(() => URL.revokeObjectURL(blobUrl), 5000);
            })
            .catch((err) => {
                message_error(err.message);
            })
            .finally(() => {
                $btn.prop('disabled', false);
            });
    });

    function buildCommissionMessage(report) {
        const s = report.summary;
        const lines = [
            `*RESUMEN DE COMISIONES*`,
            `👤 *Vendedor:* ${report.presale_name}`,
            `📅 *Período:* ${report.start_date} al ${report.end_date}`,
            `----------------------------------`,
            `*DETALLE DE VENTAS:*`,
        ];

        if (report.items.length === 0) {
            lines.push(`_Sin ventas registradas en este período._`);
        } else {
            report.items.forEach((item) => {
                const total = parseFloat(item.total_money).toFixed(2);
                lines.push(`• ${item.cant}x ${item.product} — C$ ${total}`);
            });
        }

        lines.push(
            `----------------------------------`,
            `📦 *Unidades totales:* ${s.total_cant}`,
            `💵 *Total vendido:* C$ ${parseFloat(s.total_money).toFixed(2)}`,
            `📊 *Comisión aplicada:* ${s.commission_pct}%`,
            `✅ *TOTAL A PAGAR:* C$ ${parseFloat(s.commission_amount).toFixed(2)}`
        );
        if (s.total_pending_credit > 0) {
            lines.push(`🧾 *Crédito pendiente:* -C$ ${parseFloat(s.total_pending_credit).toFixed(2)}`);
            lines.push(`💰 *NETO A ENTREGAR:* C$ ${parseFloat(s.net_to_pay).toFixed(2)}`);
        }

        if (currentReport.payments) {
            const p = currentReport.payments;
            lines.push('💳 *Desglose de pagos:*');
            if (p.cash.total > 0) lines.push(`  • Efectivo: ${formatMoney(p.cash.total)} (${p.cash.count})`);
            if (p.pos.total > 0) lines.push(`  • POS: ${formatMoney(p.pos.total)} (${p.pos.count})`);
            if (p.transfer.total > 0) lines.push(`  • Transferencia: ${formatMoney(p.transfer.total)} (${p.transfer.count})`);
            if (p.credit.total > 0) lines.push(`  • Crédito: ${formatMoney(p.credit.total)} (${p.credit.count})`);
        }

        return lines.join('\n');
    }

// 1. Enviar directo por WhatsApp
    $('#btn-send-whatsapp').on('click', function () {
        if (!currentReport) return;

        const message = buildCommissionMessage(currentReport);
        const encodedMsg = encodeURIComponent(message);
        const phone = currentReport.presale_phone;

        // Si el usuario tiene teléfono guardado (ej. 50588887777), abre su chat directo.
        // Si no tiene, abre WhatsApp para que elijas el contacto manualmente.
        const url = phone
            ? `https://wa.me/505${phone}?text=${encodedMsg}`
            : `https://wa.me/?text=${encodedMsg}`;

        window.open(url, '_blank');
    });

// 2. Copiar al portapapeles (útil si prefieres pegarlo en correo o Slack)
    $('#btn-copy-summary').on('click', function () {
        if (!currentReport) return;

        const message = buildCommissionMessage(currentReport);
        navigator.clipboard.writeText(message).then(() => {
            Swal.fire({
                icon: 'success',
                title: 'Resumen copiado',
                text: 'Ya puedes pegarlo donde necesites.',
                timer: 1500,
                showConfirmButton: false,
            });
        });
    });


    function updateSummaryCards(response) {
        const s = response.summary;
        $('#lbl-presale').text(response.presale_name);
        $('#lbl-total-cant').text(s.total_cant);
        $('#lbl-total-money').text('C$ ' + parseFloat(s.total_money).toFixed(2));
        $('#lbl-pct').text(s.commission_pct);
        $('#lbl-commission').text('C$ ' + parseFloat(s.commission_amount).toFixed(2));
        $('#lbl-pending-credit').text('C$ ' + parseFloat(s.total_pending_credit || 0).toFixed(2));

        const net = parseFloat(s.net_to_pay ?? s.commission_amount);
        $('#lbl-net-pay')
            .text('C$ ' + net.toFixed(2))
            .toggleClass('text-danger', net < 0)
            .toggleClass('text-dark', net >= 0);

        $('#commission-summary').removeClass('d-none');
    }

    function formatMoney(value) {
        return 'C$ ' + parseFloat(value || 0).toLocaleString('en-US', {
            minimumFractionDigits: 2,
            maximumFractionDigits: 2,
        });
    }

    function renderPaymentsBreakdown(payments, totalMoney) {
        const $section = $('#payments-breakdown-section');

        if (!payments || !totalMoney || totalMoney <= 0) {
            $section.addClass('d-none');
            return;
        }

        const methods = ['cash', 'pos', 'transfer', 'credit'];
        let totalInvoices = 0;

        methods.forEach((key) => {
            const item = payments[key] || {total: 0, count: 0};
            const amount = parseFloat(item.total || 0);
            const count = parseInt(item.count || 0, 10);
            const pct = totalMoney > 0 ? ((amount / totalMoney) * 100).toFixed(1) : '0.0';

            totalInvoices += count;

            $(`#lbl-pay-${key}`).text(formatMoney(amount));
            $(`#lbl-pay-${key}-meta`).text(`${count} fact. (${pct}%)`);
            $(`#bar-${key}`).css('width', `${pct}%`);
        });

        $('#lbl-payments-invoices').text(`${totalInvoices} factura(s) en total`);
        $section.removeClass('d-none');
    }

    function renderPendingCredits(credits) {
        const $section = $('#pending-credits-section');
        const $tbody = $('#tbody-pending-credits');
        $tbody.empty();

        if (!credits || credits.length === 0) {
            $section.addClass('d-none');
            return;
        }

        $('#badge-credits-count').text(credits.length);

        credits.forEach((c) => {
            const actionTd = IS_SUPERUSER
                ? `<td class="text-center pe-3">
                   <button type="button"
                           class="btn btn-outline-success btn-sm btn-apply-credit"
                           data-id="${c.id}"
                           data-amount="${c.total}"
                           data-order="${c.purchase_order}">
                       <i class="fas fa-check-circle"></i> Cancelar
                   </button>
               </td>`
                : '';

            $tbody.append(`
            <tr id="credit-row-${c.id}">
                <td class="ps-3">${c.date}</td>
                <td class="fw-semibold">${c.purchase_order}</td>
                <td class="text-end fw-bold text-danger">C$ ${parseFloat(c.total).toFixed(2)}</td>
                ${actionTd}
            </tr>
        `);
        });

        $section.removeClass('d-none');
    }

    // CANCELACION DE CREADIRTOS

    $(document).on('click', '.btn-apply-credit', function () {
        const $btn = $(this);
        const saleId = $btn.data('id');
        const amount = parseFloat($btn.data('amount'));
        const order = $btn.data('order');

        Swal.fire({
            title: '¿Marcar crédito como cancelado?',
            html: `Factura <b>${order}</b> por <b>C$ ${amount.toFixed(2)}</b>.<br>Esta acción no se puede deshacer.`,
            icon: 'warning',
            showCancelButton: true,
            confirmButtonColor: '#198754',
            cancelButtonColor: '#6c757d',
            confirmButtonText: 'Sí, cancelar',
            cancelButtonText: 'No',
        }).then((result) => {
            if (!result.isConfirmed) return;

            $btn.prop('disabled', true);

            $.ajax({
                url: '/pos/sale/', // Ajusta a la URL donde vive tu action 'apply_credit'
                type: 'POST',
                data: {
                    action: 'apply_credit',
                    id: saleId,
                },
                dataType: 'json',
                headers: {'X-CSRFToken': csrftoken},
            }).done(function (res) {
                if (res.error) {
                    Swal.fire('Error', res.error, 'error');
                    $btn.prop('disabled', false);
                    return;
                }

                // Actualizar estado en memoria y recalcular tarjetas en vivo
                if (currentReport) {
                    currentReport.pending_credits = currentReport.pending_credits.filter(
                        (c) => c.id !== saleId
                    );
                    currentReport.summary.total_pending_credit = Math.max(
                        0,
                        parseFloat((currentReport.summary.total_pending_credit - amount).toFixed(2))
                    );
                    currentReport.summary.net_to_pay = parseFloat(
                        (currentReport.summary.commission_amount - currentReport.summary.total_pending_credit).toFixed(2)
                    );

                    updateSummaryCards(currentReport);
                    renderPendingCredits(currentReport.pending_credits);
                }

                Swal.fire({
                    icon: 'success',
                    title: 'Factura cancelada',
                    timer: 1400,
                    showConfirmButton: false,
                });
            }).fail(function () {
                Swal.fire('Error', 'No se pudo procesar la solicitud.', 'error');
                $btn.prop('disabled', false);
            });
        });
    });

    $('.drp-buttons').hide();
});