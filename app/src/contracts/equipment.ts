export const equipmentStates = ['running', 'stopped', 'faulted'] as const
export type EquipmentState = (typeof equipmentStates)[number]

export interface EquipmentObservation {
  readonly state: EquipmentState
  readonly reason?: string
}
