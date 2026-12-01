/*
 * External functions for tests/test_graph.py, compiled by the tests against
 * the PDC headers. They need no optional libraries, so the transformation and
 * analysis tests run on any PDC build that has PDC TF/AN.
 */
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>

#include "pdc_public.h"
#include "pdc_tf_user.h"
#include "pdc_an_user.h"

/*
 * A function's "params" string in the graph JSON, if set, names a file that
 * the function appends its name to, so the tests can check the server ran it.
 */
static void
log_call(const char *params_str, const char *name)
{
    if (params_str == NULL || params_str[0] == '\0')
        return;
    FILE *f = fopen(params_str, "a");
    if (f == NULL)
        return;
    fprintf(f, "%s\n", name);
    fclose(f);
}

static uint64_t
num_elements(pdc_tf_region_t region)
{
    uint64_t n = 1;
    for (size_t i = 0; i < region.ndim; i++)
        n *= region.size[i];
    return n;
}

static bool
is_int32(pdc_tf_region_t region)
{
    return region.pdc_var_type == PDC_INT || region.pdc_var_type == PDC_INT32;
}

/* Transformation: adds 1 to every element on the way to storage. */
bool
test_add_one(pdc_tf_internal_param *internal_param, char *params_str, void **region_data,
             pdc_tf_region_t input_region, pdc_tf_region_t *output_region)
{
    if (!is_int32(input_region))
        return false;
    int32_t *data = *region_data;
    for (uint64_t i = 0; i < num_elements(input_region); i++)
        data[i] += 1;
    log_call(params_str, "test_add_one");
    return true;
}

/* Transformation: inverse of test_add_one, run on the way back from storage. */
bool
test_sub_one(pdc_tf_internal_param *internal_param, char *params_str, void **region_data,
             pdc_tf_region_t input_region, pdc_tf_region_t *output_region)
{
    if (!is_int32(input_region))
        return false;
    int32_t *data = *region_data;
    for (uint64_t i = 0; i < num_elements(input_region); i++)
        data[i] -= 1;
    log_call(params_str, "test_sub_one");
    return true;
}

/* Analysis: element-wise sum of two int32 inputs into one int32 output. */
bool
test_sum(pdc_tf_internal_param *internal_param, char *params_str, void **input_bufs,
         pdc_tf_region_t *input_regions, int num_inputs, void **output_bufs, pdc_tf_region_t *output_regions,
         int num_outputs)
{
    if (num_inputs != 2 || num_outputs != 1 || !is_int32(input_regions[0]) || !is_int32(input_regions[1]))
        return false;
    uint64_t n = num_elements(input_regions[0]);
    if (num_elements(input_regions[1]) != n)
        return false;
    int32_t *out = malloc(n * sizeof(int32_t));
    if (out == NULL)
        return false;
    const int32_t *a = input_bufs[0], *b = input_bufs[1];
    for (uint64_t i = 0; i < n; i++)
        out[i] = a[i] + b[i];
    output_bufs[0]    = out;
    output_regions[0] = input_regions[0];
    log_call(params_str, "test_sum");
    return true;
}
