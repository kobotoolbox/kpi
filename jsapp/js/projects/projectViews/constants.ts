import type { ComboboxItem } from '#/components/common/select.types'
import { DEPLOYMENT_STATUS_LABELS } from '#/constants'
import { recordEntries } from '#/utils'

export type OrderDirection = 'ascending' | 'descending'

export const HOME_VIEW = {
  uid: 'kobo_my_projects',
  name: t('My Projects'),
}

export const ORG_VIEW = {
  uid: 'kobo_my_organization_projects',
  name: t('##organization name## Projects'),
}

export interface ProjectsFilterDefinition {
  fieldName?: ProjectFieldName
  condition?: FilterConditionName
  /** A list for fields with `valueOptions`, but older saved filters may have a string. */
  value?: string | string[]
}

// NOTE: if you plan to add a condition, make sure to re-check
// `availableFilters` for each field definition.
export type FilterConditionName =
  | 'contains'
  | 'doesNotContain'
  | 'endsWith'
  | 'is'
  | 'isEmpty'
  // *Object conditions are for the sector field, a JSON object. List fields use the plain ones.
  | 'isEmptyObject'
  | 'isNot'
  | 'isNotEmpty'
  | 'isNotEmptyObject'
  // *On conditions are for date fields
  | 'isOn'
  | 'isOnOrAfter'
  | 'isOnOrBefore'
  | 'startsWith'
interface FilterConditionDefinition {
  name: FilterConditionName
  label: string
  requiresValue: boolean
  filterQuery: string
}
type FilterConditions = { [P in FilterConditionName]: FilterConditionDefinition }
export const FILTER_CONDITIONS: FilterConditions = {
  is: {
    name: 'is',
    label: t('Is'),
    requiresValue: true,
    filterQuery: '<field>__iexact:<term>',
  },
  isNot: {
    name: 'isNot',
    label: t('Is not'),
    requiresValue: true,
    filterQuery: 'NOT <field>__iexact:<term>',
  },
  contains: {
    name: 'contains',
    label: t('Contains'),
    requiresValue: true,
    filterQuery: '<field>__icontains:<term>',
  },
  doesNotContain: {
    name: 'doesNotContain',
    label: t('Does not contain'),
    requiresValue: true,
    filterQuery: 'NOT <field>__icontains:<term>',
  },
  startsWith: {
    name: 'startsWith',
    label: t('Starts with'),
    requiresValue: true,
    filterQuery: '<field>__istartswith:<term>',
  },
  endsWith: {
    name: 'endsWith',
    label: t('Ends with'),
    requiresValue: true,
    filterQuery: '<field>__iendswith:<term>',
  },
  isEmpty: {
    name: 'isEmpty',
    label: t('Is empty'),
    requiresValue: false,
    filterQuery: '<field>:""',
  },
  isEmptyObject: {
    name: 'isEmptyObject',
    label: t('Is empty'),
    requiresValue: false,
    filterQuery: '<field>__iexact:{}',
  },
  isNotEmpty: {
    name: 'isNotEmpty',
    label: t('Is not empty'),
    requiresValue: false,
    filterQuery: 'NOT <field>:""',
  },
  isNotEmptyObject: {
    name: 'isNotEmptyObject',
    label: t('Is not empty'),
    requiresValue: false,
    filterQuery: 'NOT <field>__iexact:{}',
  },
  // `<dayStart>` and `<dayEnd>` are the local midnights around the picked day.
  isOn: {
    name: 'isOn',
    label: t('Is'),
    requiresValue: true,
    filterQuery: '<field>__gte:<dayStart> AND <field>__lt:<dayEnd>',
  },
  isOnOrAfter: {
    name: 'isOnOrAfter',
    label: t('On or after'),
    requiresValue: true,
    filterQuery: '<field>__gte:<dayStart>',
  },
  isOnOrBefore: {
    name: 'isOnOrBefore',
    label: t('On or before'),
    requiresValue: true,
    filterQuery: '<field>__lt:<dayEnd>',
  },
}

export type ProjectFieldName =
  | 'countries'
  | 'createdBy'
  | 'dateDeployed'
  | 'dateModified'
  | 'description'
  | 'languages'
  | 'lastModifiedBy'
  | 'name'
  | 'ownerEmail'
  | 'ownerFullName'
  | 'ownerOrganization'
  | 'ownerUsername'
  | 'sector'
  | 'status'
  | 'submissions'

export interface ProjectFieldDefinition {
  name: ProjectFieldName
  label: string
  /** Backend property name used for filtering. */
  apiFilteringName: string
  /** Backend property name used for ordering. */
  apiOrderingName: string
  /** Some of the fields (e.g. `submission`) doesn't allow any filtering yet. */
  availableConditions: FilterConditionName[]
  /** Fixed values to pick from, shown as a multiselect. Sector and countries use `envStore` choices instead. */
  valueOptions?: Array<ComboboxItem<string>>
  /** Filtered with a date picker, and values are `YYYY-MM-DD`. */
  isDate?: boolean
}

type ProjectFields = { [P in ProjectFieldName]: ProjectFieldDefinition }
/**
 * A full list of available fields for projects. Order is important here, as it
 * influences the order these will be displayed in UI.
 */
export const PROJECT_FIELDS: ProjectFields = {
  /**
   * NOTE: Regardless of user settings, we should keep the name field column
   * always visible. We keep this comment here, as multiple places are ensuring
   * this condition is met.
   */
  name: {
    name: 'name',
    label: t('Project name'),
    apiFilteringName: 'name',
    apiOrderingName: 'name',
    availableConditions: ['contains', 'doesNotContain', 'endsWith', 'is', 'isNot', 'startsWith'],
  },
  description: {
    name: 'description',
    label: t('Description'),
    apiFilteringName: 'settings__description',
    apiOrderingName: 'settings__description',
    availableConditions: [
      'contains',
      'doesNotContain',
      'endsWith',
      'is',
      'isEmpty',
      'isNot',
      'isNotEmpty',
      'startsWith',
    ],
  },
  status: {
    name: 'status',
    label: t('Status'),
    apiFilteringName: '_deployment_status',
    apiOrderingName: '_deployment_status',
    availableConditions: ['is', 'isNot'],
    valueOptions: recordEntries(DEPLOYMENT_STATUS_LABELS).map(([value, label]) => {
      return { value, label }
    }),
  },
  ownerUsername: {
    name: 'ownerUsername',
    label: t('Owner'),
    apiFilteringName: 'search_field',
    apiOrderingName: 'search_field',
    availableConditions: ['contains', 'doesNotContain', 'endsWith', 'is', 'isNot', 'startsWith'],
  },
  ownerFullName: {
    name: 'ownerFullName',
    label: t('Owner name'),
    apiFilteringName: 'owner__extra_details__data__name',
    apiOrderingName: 'owner__extra_details__data__name',
    availableConditions: [
      'contains',
      'doesNotContain',
      'endsWith',
      'is',
      'isEmpty',
      'isNot',
      'isNotEmpty',
      'startsWith',
    ],
  },
  ownerEmail: {
    name: 'ownerEmail',
    label: t('Owner email'),
    apiFilteringName: 'owner__email',
    apiOrderingName: 'owner__email',
    availableConditions: [
      'contains',
      'doesNotContain',
      'endsWith',
      'is',
      'isEmpty',
      'isNot',
      'isNotEmpty',
      'startsWith',
    ],
  },
  ownerOrganization: {
    name: 'ownerOrganization',
    label: t('Owner organization'),
    apiFilteringName: 'owner__organizations_organization__name',
    // We keep old ordering name here to avoid duplicate rows from a M2M ordering traversal
    apiOrderingName: 'owner__extra_details__data__organization',
    availableConditions: [
      'contains',
      'doesNotContain',
      'endsWith',
      'is',
      'isEmpty',
      'isNot',
      'isNotEmpty',
      'startsWith',
    ],
  },
  lastModifiedBy: {
    name: 'lastModifiedBy',
    label: t('Last edited'),
    apiFilteringName: 'last_modified_by',
    apiOrderingName: 'last_modified_by',
    availableConditions: ['contains', 'doesNotContain', 'endsWith', 'is', 'isNot', 'startsWith'],
  },
  createdBy: {
    name: 'createdBy',
    label: t('Created by'),
    apiFilteringName: 'created_by',
    apiOrderingName: 'created_by',
    availableConditions: ['contains', 'doesNotContain', 'endsWith', 'is', 'isNot', 'startsWith'],
  },
  dateModified: {
    name: 'dateModified',
    label: t('Date modified'),
    apiFilteringName: 'date_modified',
    apiOrderingName: 'date_modified',
    availableConditions: ['isOn', 'isOnOrAfter', 'isOnOrBefore'],
    isDate: true,
  },
  dateDeployed: {
    name: 'dateDeployed',
    label: t('Date deployed'),
    apiFilteringName: 'date_deployed',
    apiOrderingName: 'date_deployed',
    availableConditions: ['isOn', 'isOnOrAfter', 'isOnOrBefore'],
    isDate: true,
  },
  sector: {
    name: 'sector',
    label: t('Sector'),
    apiFilteringName: 'settings__sector',
    apiOrderingName: 'settings__sector',
    availableConditions: ['contains', 'doesNotContain', 'isEmptyObject', 'isNotEmptyObject'],
  },
  countries: {
    name: 'countries',
    label: t('Countries'),
    apiFilteringName: 'settings__country_codes[]',
    apiOrderingName: 'settings__country_codes[]',
    availableConditions: ['contains', 'doesNotContain', 'is', 'isEmpty', 'isNot', 'isNotEmpty'],
  },
  languages: {
    name: 'languages',
    label: t('Languages'),
    apiFilteringName: 'summary__languages[]',
    apiOrderingName: 'summary__languages[]',
    availableConditions: ['contains', 'doesNotContain', 'is', 'isEmpty', 'isNot', 'isNotEmpty'],
  },
  submissions: {
    name: 'submissions',
    label: t('Submissions'),
    apiFilteringName: 'deployment__submission_count',
    apiOrderingName: 'deployment__submission_count',
    availableConditions: [],
  },
}

/**
 * The fields that the `/api/v2/project-views/<uid>/assets/` endpoint is able
 * to order the data by. AKA the default orderable fields.
 */
export const DEFAULT_ORDERABLE_FIELDS: ProjectFieldName[] = [
  'createdBy',
  'dateDeployed',
  'dateModified',
  'description',
  'lastModifiedBy',
  'name',
  'ownerEmail',
  'ownerFullName',
  'ownerOrganization',
  'sector',
  'status',
]

/**
 * The fields that the `/api/v2/assets/` endpoint can order the data by. AKA
 * the orderable fields for the "My Projects" route.
 */
export const HOME_ORDERABLE_FIELDS: ProjectFieldName[] = [
  'createdBy',
  'dateModified',
  'dateDeployed',
  'lastModifiedBy',
  'name',
  'status',
]

export const DEFAULT_EXCLUDED_FIELDS: ProjectFieldName[] = []

/**
 * The inital fields that are going to be displayed. We also use them with
 * "reset" fields button.
 */
export const DEFAULT_VISIBLE_FIELDS: ProjectFieldName[] = [
  'countries',
  'dateModified',
  'dateDeployed',
  'lastModifiedBy',
  'name',
  'ownerUsername',
  'status',
  'submissions',
]

/** An override default list (instead of DEFAULT_VISIBLE_FIELDS) */
export const HOME_DEFAULT_VISIBLE_FIELDS: ProjectFieldName[] = [
  'dateModified',
  'dateDeployed',
  'lastModifiedBy',
  'name',
  'ownerUsername',
  'status',
  'submissions',
]

/**
 * These are fields not available on the `/api/v2/assets/` endpoint - there is
 * no point in displaying them to the user.
 */
export const HOME_EXCLUDED_FIELDS: ProjectFieldName[] = ['ownerEmail', 'ownerFullName', 'ownerOrganization']
