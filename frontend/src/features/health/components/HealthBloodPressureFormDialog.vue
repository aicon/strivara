<script setup lang="ts">
import { computed, watch } from 'vue'
import { useI18n } from 'vue-i18n'

import type { Schemas } from '@/types'
import type { BloodPressureEntry, BloodPressureInput } from '@/features/health/types'
import type { Validator } from '@/utils/validators'

import { FormDialog } from '@/components/ui/form-dialog'
import { FormField } from '@/components/ui/form-field'
import { inputFieldClass } from '@/components/ui/input/fieldClasses'
import { useForm } from '@/composables/useForm'
import { kgToLbs, lbsToKg } from '@/utils/units'
import { toNumberOrNull } from '@/utils/number'
import { compose, required } from '@/utils/validators'
import {
  useCreateBloodPressureMutation,
  useUpdateBloodPressureMutation,
} from '@/features/health/composables/useHealth'

const open = defineModel<boolean>('open', { required: true })

const props = withDefaults(
  defineProps<{
    /** The reading being edited, or null when logging a new one. */
    entry?: BloodPressureEntry | null
    /** The viewer's measurement system. */
    units: Schemas['Units']
  }>(),
  { entry: null },
)

const emit = defineEmits<{
  success: [message: string]
  error: [message: string]
}>()

const { t } = useI18n()
const createMutation = useCreateBloodPressureMutation()
const updateMutation = useUpdateBloodPressureMutation()

interface FormValues {
  measuredAt: string
  // `<input type="number">` v-model yields a number once the field has a value.
  systolic: string | number
  diastolic: string | number
  pulse: string | number
  weight: string | number
  arrhythmia: boolean
}

/** Local datetime-local value for "now". */
function nowLocal(): string {
  const date = new Date()
  const pad = (value: number) => String(value).padStart(2, '0')
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}T${pad(date.getHours())}:${pad(date.getMinutes())}`
}

/** Turns a stored ISO time into a datetime-local value. */
function toLocalInput(iso: string): string {
  const date = new Date(iso)
  if (Number.isNaN(date.getTime())) {
    return nowLocal()
  }
  const pad = (value: number) => String(value).padStart(2, '0')
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}T${pad(date.getHours())}:${pad(date.getMinutes())}`
}

function defaultValues(): FormValues {
  return {
    measuredAt: nowLocal(),
    systolic: '',
    diastolic: '',
    pulse: '',
    weight: '',
    arrhythmia: false,
  }
}

/** Accepts an integer inside an inclusive range. */
function inRange(min: number, max: number, message: string): Validator<string | number> {
  return (value) => {
    const parsed = toNumberOrNull(value)
    if (parsed === null || !Number.isInteger(parsed) || parsed < min || parsed > max) {
      return message
    }
    return null
  }
}

function displayWeight(kg: number | null): string {
  if (kg === null) {
    return ''
  }
  const value = props.units === 'imperial' ? kgToLbs(kg) : kg
  return String(Math.round(value * 10) / 10)
}

function weightToKg(raw: string | number): number | null {
  const value = toNumberOrNull(raw)
  if (value === null) {
    return null
  }
  const kg = props.units === 'imperial' ? lbsToKg(value) : value
  return Math.round(kg * 1000) / 1000
}

function buildInput(values: FormValues): BloodPressureInput {
  return {
    measuredAt: new Date(values.measuredAt).toISOString(),
    systolic: Number(values.systolic),
    diastolic: Number(values.diastolic),
    pulse: Number(values.pulse),
    weightKg: weightToKg(values.weight),
    arrhythmia: values.arrhythmia,
  }
}

async function submitForm(values: FormValues): Promise<void> {
  const systolic = toNumberOrNull(values.systolic)
  const diastolic = toNumberOrNull(values.diastolic)
  if (systolic !== null && diastolic !== null && diastolic >= systolic) {
    emit('error', t('health.bloodPressure.form.diastolicInvalid'))
    return
  }
  const input = buildInput(values)
  try {
    if (props.entry) {
      await updateMutation.mutateAsync({ id: props.entry.id, userId: props.entry.userId, input })
      emit('success', t('health.bloodPressure.form.updateSuccess'))
    } else {
      await createMutation.mutateAsync(input)
      emit('success', t('health.bloodPressure.form.createSuccess'))
    }
    open.value = false
  } catch {
    emit('error', t('health.bloodPressure.form.saveError'))
  }
}

const { values, errors, isValid, isSubmitting, handleSubmit, handleBlur, reset } =
  useForm<FormValues>({
    initialValues: defaultValues(),
    validators: {
      measuredAt: required<string>(t('health.bloodPressure.form.measuredAtRequired')),
      systolic: compose(
        required<string | number>(t('health.bloodPressure.form.systolicInvalid')),
        inRange(90, 200, t('health.bloodPressure.form.systolicInvalid')),
      ),
      diastolic: compose(
        required<string | number>(t('health.bloodPressure.form.diastolicInvalid')),
        inRange(50, 130, t('health.bloodPressure.form.diastolicInvalid')),
      ),
      pulse: compose(
        required<string | number>(t('health.bloodPressure.form.pulseInvalid')),
        inRange(40, 160, t('health.bloodPressure.form.pulseInvalid')),
      ),
      weight: (value) => {
        // Optional. A number input's v-model is a number, so this must not
        // call `trim` — that throw replaces the whole health section.
        if (typeof value === 'string' && value.trim() === '') {
          return null
        }
        const parsed = toNumberOrNull(value)
        return parsed === null || parsed <= 0 ? t('health.bloodPressure.form.weightInvalid') : null
      },
    },
    onSubmit: submitForm,
  })

const isEditing = computed(() => props.entry !== null)
const dialogTitle = computed(() =>
  isEditing.value
    ? t('health.bloodPressure.form.editTitle')
    : t('health.bloodPressure.form.addTitle'),
)
const massUnit = computed(() => (props.units === 'imperial' ? 'lb' : 'kg'))

function populate(): void {
  reset()
  const entry = props.entry
  if (!entry) {
    values.measuredAt = nowLocal()
    return
  }
  values.measuredAt = toLocalInput(entry.measuredAt)
  values.systolic = String(entry.systolic)
  values.diastolic = String(entry.diastolic)
  values.pulse = String(entry.pulse)
  values.weight = displayWeight(entry.weightKg)
  values.arrhythmia = entry.arrhythmia
}

watch(open, (isOpen) => {
  if (isOpen) {
    populate()
  }
})
</script>

<template>
  <FormDialog
    v-model:open="open"
    :title="dialogTitle"
    :description="t('health.bloodPressure.form.description')"
    :submit-label="
      isEditing ? t('health.bloodPressure.form.save') : t('health.bloodPressure.form.create')
    "
    :cancel-label="t('health.bloodPressure.form.cancel')"
    :close-label="t('health.bloodPressure.form.close')"
    :submitting="isSubmitting"
    :can-submit="isValid"
    @submit="handleSubmit"
  >
    <div class="grid grid-cols-1 gap-2 sm:grid-cols-2">
      <FormField
        class="sm:col-span-2"
        :label="t('health.bloodPressure.form.measuredAt')"
        :error="errors.measuredAt"
        required
      >
        <template #default="{ fieldId, describedBy, invalid }">
          <input
            :id="fieldId"
            v-model="values.measuredAt"
            :class="inputFieldClass"
            :aria-describedby="describedBy"
            :aria-invalid="invalid"
            type="datetime-local"
            :disabled="isSubmitting"
            @blur="handleBlur('measuredAt')"
          />
        </template>
      </FormField>
      <FormField :label="t('health.bloodPressure.form.systolic')" :error="errors.systolic" required>
        <template #default="{ fieldId, describedBy, invalid }">
          <input
            :id="fieldId"
            v-model="values.systolic"
            :class="inputFieldClass"
            :aria-describedby="describedBy"
            :aria-invalid="invalid"
            type="number"
            min="90"
            max="200"
            step="1"
            :disabled="isSubmitting"
            @blur="handleBlur('systolic')"
          />
        </template>
      </FormField>
      <FormField
        :label="t('health.bloodPressure.form.diastolic')"
        :error="errors.diastolic"
        required
      >
        <template #default="{ fieldId, describedBy, invalid }">
          <input
            :id="fieldId"
            v-model="values.diastolic"
            :class="inputFieldClass"
            :aria-describedby="describedBy"
            :aria-invalid="invalid"
            type="number"
            min="50"
            max="130"
            step="1"
            :disabled="isSubmitting"
            @blur="handleBlur('diastolic')"
          />
        </template>
      </FormField>
      <FormField :label="t('health.bloodPressure.form.pulse')" :error="errors.pulse" required>
        <template #default="{ fieldId, describedBy, invalid }">
          <input
            :id="fieldId"
            v-model="values.pulse"
            :class="inputFieldClass"
            :aria-describedby="describedBy"
            :aria-invalid="invalid"
            type="number"
            min="40"
            max="160"
            step="1"
            :disabled="isSubmitting"
            @blur="handleBlur('pulse')"
          />
        </template>
      </FormField>
      <FormField
        :label="`${t('health.bloodPressure.form.weight')} (${massUnit})`"
        :error="errors.weight"
      >
        <template #default="{ fieldId, describedBy, invalid }">
          <input
            :id="fieldId"
            v-model="values.weight"
            :class="inputFieldClass"
            :aria-describedby="describedBy"
            :aria-invalid="invalid"
            type="number"
            min="0"
            step="0.1"
            :disabled="isSubmitting"
            @blur="handleBlur('weight')"
          />
        </template>
      </FormField>
      <label class="flex items-center gap-2 text-body sm:col-span-2">
        <input v-model="values.arrhythmia" type="checkbox" :disabled="isSubmitting" />
        {{ t('health.bloodPressure.form.arrhythmia') }}
      </label>
    </div>
  </FormDialog>
</template>
