import type { FlowModule, ReducerSlice } from '../contracts/replay'
import { applyCommonMeta, ensureActor, mergeMeta } from './shared'

const reduce: ReducerSlice = (world, event, context) => {
  const cartId = event.actorId
  const station = event.toLoc ?? event.fromLoc
  if (!cartId || !station) return
  const cart = ensureActor(world, cartId, 'PICK_CART', context.posOf(station))
  cart.kind = 'PICK_CART'
  cart.pos = [...context.posOf(station)]
  cart.move = undefined
  cart.renderPos = undefined
  cart.visible = true
  cart.carrying = false
  applyCommonMeta(cart, event, context)
  const count = event.payload?.cartons
  if (event.type === 'CART_DROPOFF') {
    const cartons = Array.isArray(count) ? count.length : 0
    mergeMeta(cart, { activity: `Unloading ${cartons} cartons`, handledUntil: event.ts + Number(event.payload?.handleMs ?? 0) })
    return
  }
  const id = event.refs.lpn
  if (!id) return
  const carton = ensureActor(world, id, 'CARTON', cart.pos)
  carton.visible = true
  carton.move = undefined
  carton.renderPos = undefined
  carton.carriedBy = cartId
  carton.carriedSlot = typeof event.payload?.slot === 'number' ? event.payload.slot : 0
  carton.service = event.payload?.service
  mergeMeta(carton, { lpn: id, cart: cartId, orderId: event.refs.orderId, activity: `On cart ${cartId}` })
  mergeMeta(cart, { activity: `Setting up ${id}`, handledUntil: event.ts + (event.durMs ?? 0) })
}

export const cart: FlowModule = { id: 'cart', eventTypes: ['CART_SETUP', 'CART_DROPOFF'], reduce }
