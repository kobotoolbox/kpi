import { JSDOM } from 'jsdom'

const URL = 'https://biomejs.dev/linter/rules-sources'

/**
 * Usage:
 * ```bash
 * node scripts/eslintBiome.mjs > tmp.json
 * # copy tmp.json to eslint.config.mjs
 */
;(async () => {
  try {
    const response = await fetch(URL)
    if (!response.ok) {
      throw new Error(`Failed to fetch URL: ${response.statusText}`)
    }
    const html = await response.text()
    const { document } = new JSDOM(html).window

    let str = '{\n'
    for (const section of document.querySelectorAll('h3')) {
      let sectionName = section.textContent.trim().toLowerCase().replace(/ /g, '-') + '/'

      if (sectionName === 'clippy/') continue // Not ESlint stuff

      // Rename section as required in configuration
      if (sectionName === 'eslint/') sectionName = ''
      if (sectionName === 'eslint-plugin-react/') sectionName = 'react/'
      if (sectionName === 'eslint-plugin-react-hooks/') sectionName = 'react-hooks/'
      if (sectionName === 'eslint-plugin-react-refresh/') sectionName = 'react-refresh/'
      if (sectionName === 'typescript-eslint/') sectionName = '@typescript-eslint/'

      // On biomejs.dev each h3 is wrapped in a heading div, and the rules table comes right after that wrapper.
      const table = section.parentElement.nextElementSibling
      const rulesList = table?.matches('table') ? table.querySelectorAll('tbody > tr') : []
      for (const rule of rulesList) {
        const [eslintRule, biomeRule] = rule.querySelectorAll(':scope > td')
        const row = `  "${sectionName}${eslintRule.textContent}": "off", // ${biomeRule.textContent}`
        str += row + '\n'
      }
    }
    str += '}'
    console.log(str)
  } catch (error) {
    console.error('Error fetching or processing data:', error.message)
  }
})()
