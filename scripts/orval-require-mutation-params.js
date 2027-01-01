const fs = require('fs')
const path = require('path')

// `allParamsOptional` also makes path params nullable in mutation variables, where nothing guards against a missing one.
const reactQueryDir = path.join(__dirname, '../jsapp/js/api/react-query')

for (const tag of fs.readdirSync(reactQueryDir)) {
  const file = path.join(reactQueryDir, tag, 'index.ts')
  const source = fs.readFileSync(file, 'utf8')
  const result = source.replace(/export type \w+MutationVariables = \{[^}]*\}/g, (type) =>
    type.replaceAll(' | undefined | null', ''),
  )
  if (result !== source) fs.writeFileSync(file, result)
}
