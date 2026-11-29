# Órdenes pendientes en SQS

El caso EventPass exige aceptar una orden como pendiente y emitir los tickets después de verificar el aforo. La cola no sustituye la base de Órdenes: el productor debe guardar la orden antes de enviar el mensaje. Tickets no publica mensajes; Lambda consumirá la cola y llamará a Eventos y Tickets cuando exista esa integración.

## Colas de AWS Academy

Desde este repositorio, con AWS CLI configurado en la cuenta del laboratorio:

```sh
python infra/aws/provision_sqs.py
```

El script es idempotente y usa solo `us-east-1`. Crea o reconcilia estas colas estándar:

| Cola | Uso | Configuración |
|---|---|---|
| `eventpass-ordenes-pendientes` | Órdenes guardadas como pendientes, aún sin confirmar aforo. | Visibilidad 120 s, retención 4 días, espera de recepción 20 s, cifrado administrado por SQS. |
| `eventpass-ordenes-fallidas` | Mensajes que agotaron cinco recepciones sin completarse. | Retención 14 días, cifrado administrado por SQS; solo acepta redrive de la cola pendiente. |

El script consulta la cuenta activa y comprueba los ARN antes de asociar la cola de fallos. No guarda credenciales en archivos. El workflow `CD Tickets` lo ejecuta como etapa explícita de provisión cloud para IE5. Si una ejecución falla, se puede repetir sin borrar colas ni mensajes.

## Contrato propuesto del mensaje

```json
{
  "version": 1,
  "tipo": "ORDEN_PENDIENTE",
  "ordenId": 901,
  "usuarioId": 12,
  "eventoId": 45,
  "cantidad": 2
}
```

No se envía el JWT del comprador ni una clave de servicio a SQS. Lambda deberá usar `ordenId` para tolerar entregas repetidas, pedir primero la reserva idempotente a Eventos y solicitar la emisión a Tickets solo si hay aforo. Si falta cupo, debe registrar la orden como `RECHAZADA` y completar el mensaje; los errores transitorios podrán reintentarse y, tras agotar las recepciones, llegar a la cola de fallos. El mecanismo de actualización del estado de Órdenes todavía debe acordarse con su repositorio.

## Contrato de Tickets para Lambda

`POST /api/v1/interno/emisiones` acepta el mismo JSON de emisión que la ruta actual de Tickets (`ordenId`, `usuarioId`, `eventoId`, `cantidad`). Exige el encabezado `X-EventPass-Service-Key` igual a `INTERNAL_SERVICE_KEY` configurada localmente; la clave debe tener al menos 32 caracteres. Si queda vacía, la ruta rechaza todas las solicitudes. Un primer pedido válido responde `201`; un reintento idéntico devuelve `200` con los mismos códigos; datos distintos para la misma orden responden `409`.

Esta ruta no consulta el aforo: **Lambda debe reservarlo antes**. La ruta antigua `POST /api/v1/interno/tickets` conserva el JWT del comprador para que Órdenes no se rompa durante la transición. El secreto real se mantendrá en el `.env` del manager y en la configuración de Lambda, fuera de Git y SQS. La integración Lambda → Tickets aún no está desplegada.

La provisión de las colas se verificó en la cuenta AWS Academy `058264497385`: cifrado SQS activo, redrive hacia la cola de fallos, y envío, recepción y borrado de un mensaje de prueba. Ambas colas quedaron sin mensajes visibles después de la prueba.
