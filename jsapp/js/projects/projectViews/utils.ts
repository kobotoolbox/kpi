import moment from 'moment'
import type { FilterConditionName, ProjectFieldName, ProjectsFilterDefinition } from './constants'
import { FILTER_CONDITIONS, PROJECT_FIELDS } from './constants'

/**
 * Checks if value is required for given filter condition. If no condition is
 * provided, we assume value is needed (useful when filter is being created
 * in ProjectsFilterEditor, and we want the value input to be available before
 * condition is selected).
 */
export function isFilterConditionValueRequired(conditionName?: FilterConditionName) {
  if (conditionName) {
    const conditionDefinition = FILTER_CONDITIONS[conditionName]
    if (conditionDefinition) {
      return conditionDefinition.requiresValue
    }
  }
  return true
}

/** Conditions countries and languages offered before, mapped to what they use now. */
const LEGACY_LIST_FIELD_CONDITIONS: Partial<Record<FilterConditionName, FilterConditionName>> = {
  isEmptyObject: 'isEmpty',
  isNotEmptyObject: 'isNotEmpty',
}

/**
 * Renames old conditions in a saved filter, so the view still applies it.
 * TODO: remove this fallback after 2027-12-11.
 */
export function upgradeSavedFilter(filter: ProjectsFilterDefinition): ProjectsFilterDefinition {
  const condition = filter.condition && LEGACY_LIST_FIELD_CONDITIONS[filter.condition]
  if (condition && (filter.fieldName === 'countries' || filter.fieldName === 'languages')) {
    return { ...filter, condition }
  }
  return filter
}

/** Filter value as a list, so single and multiple values are handled the same way. */
export function getFilterValues(filter: ProjectsFilterDefinition): string[] {
  return ([] as string[]).concat(filter.value ?? []).filter(Boolean)
}

/** Checks for a full `YYYY-MM-DD` date. Filters saved before the date picker may hold partial ones like `2026-11`. */
export function isValidFilterDate(value: ProjectsFilterDefinition['value']): value is string {
  return typeof value === 'string' && moment(value, 'YYYY-MM-DD', true).isValid()
}

export function isConditionAvailableForFilter(conditionName: FilterConditionName, fieldName: ProjectFieldName) {
  const fieldDefinition = PROJECT_FIELDS[fieldName]
  return fieldDefinition.availableConditions.includes(conditionName)
}

/**
 * Returns a list of only correct filters (e.g. no missing properties allowed).
 */
export function removeIncorrectFilters(filters: ProjectsFilterDefinition[]) {
  const outcome: ProjectsFilterDefinition[] = []
  filters.forEach((filter) => {
    const isValueRequired = isFilterConditionValueRequired(filter.condition)
    if (
      filter.fieldName &&
      filter.condition &&
      isConditionAvailableForFilter(filter.condition, filter.fieldName) &&
      (!isValueRequired || getFilterValues(filter).length > 0) &&
      (!PROJECT_FIELDS[filter.fieldName].isDate || isValidFilterDate(filter.value))
    ) {
      // We rewrite filter object to avoid including value if a non-value
      // condition was selected.
      const cleanFilter: ProjectsFilterDefinition = {
        fieldName: filter.fieldName,
        condition: filter.condition,
      }
      if (isValueRequired) {
        cleanFilter.value = filter.value
      }
      outcome.push(cleanFilter)
    }
  })
  return outcome
}

export function buildQueriesFromFilters(filters: ProjectsFilterDefinition[]) {
  return removeIncorrectFilters(filters).map((filter) => {
    // It is not possible to not have these two, since `removeIncorrectFilters`
    // was run over `filters`, but TypeScript needs it.
    if (!filter.fieldName || !filter.condition) {
      return ''
    }
    const fieldDefinition = PROJECT_FIELDS[filter.fieldName]
    const conditionDefinition = FILTER_CONDITIONS[filter.condition]

    if (!conditionDefinition.requiresValue) {
      return conditionDefinition.filterQuery.replace('<field>', fieldDefinition.apiFilteringName)
    }

    const buildQuery = (field: string, term: string) => {
      const query = conditionDefinition.filterQuery
        // Date conditions use the field twice
        .replaceAll('<field>', field)
        // wrapping term in quotes to make it work with spaces
        .replace('<term>', `"${term}"`)
      if (!fieldDefinition.isDate) {
        return query
      }
      // The user's midnight, not UTC's, so results match the dates shown in the table.
      const dayStart = moment(term, 'YYYY-MM-DD')
      return query
        .replace('<dayStart>', `"${dayStart.toISOString(true)}"`)
        .replace('<dayEnd>', `"${dayStart.add(1, 'day').toISOString(true)}"`)
    }

    const valueQueries = getFilterValues(filter).map((term) => {
      // Filtering by `ownerUsername` should filter on both the owner and organization name
      if (filter.fieldName === 'ownerUsername') {
        return `(${buildQuery('search_field__owner_username', term)} OR ${buildQuery('search_field__organization_name', term)})`
      }
      return buildQuery(fieldDefinition.apiFilteringName, term)
    })

    if (valueQueries.length === 1) {
      return valueQueries[0]
    }
    // "Is" matches any of the values, "Is not" must match none of them.
    const joiner = conditionDefinition.filterQuery.startsWith('NOT ') ? ' AND ' : ' OR '
    return `(${valueQueries.join(joiner)})`
  })
}
