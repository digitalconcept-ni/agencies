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

    function loadCommissionReport(parameters) {

    }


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


// Dentro del .done(function (response) { ... }) de loadCommissionReport:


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

    $('.drp-buttons').hide();
});