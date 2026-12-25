<script setup>
import { Primitive } from "reka-ui"
import { buttonVariants } from "./variants"
import { cn } from "./cn"

const props = defineProps({
  as: { default: "button" },
  asChild: Boolean,
  variant: String,
  size: String,
  class: String,
})
</script>

<template>
  <Primitive
    data-slot="button"
    :data-variant="variant"
    :data-size="size"
    :as="as"
    :as-child="asChild"
    :class="cn(buttonVariants({ variant, size }), props.class)"
  >
    <slot />
  </Primitive>
</template>
