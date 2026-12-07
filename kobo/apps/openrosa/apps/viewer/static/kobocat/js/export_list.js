// Polls the server for pending exports and swaps in a download link as each finishes
;(() => {
  const progressUrl = document.getElementById('forms-table').dataset.progressUrl
  const firstRefreshAfter = 5000 // ms
  const refreshEvery = 8000 // ms
  // Set before each poll and cleared when any export is still pending, which stops
  // auto-refresh once everything has finished (or a poll has failed)
  let nothingToRefresh = false

  const statusOf = (anchor) => anchor.parentElement.querySelector(':scope > span.status')

  const markPending = (anchor, statusText) => {
    statusOf(anchor).textContent = statusText
    anchor.classList.replace('updating', 'refresh-export-progress')
    anchor.style.display = ''
  }

  const showResult = (cell, status) => {
    cell.replaceChildren()
    if (status.url) {
      const link = document.createElement('a')
      link.href = status.url
      link.target = '_blank'
      link.textContent = status.filename
      cell.append(link)
    } else {
      // An empty URL means the export completed but failed
      cell.append('Failed ...')
    }
  }

  const refreshExports = async (exportId) => {
    const selector = exportId ? `a[data-export="${exportId}"]` : 'a.refresh-export-progress'
    const anchors = [...document.querySelectorAll(selector)]
    nothingToRefresh = true
    if (anchors.length === 0) {
      return
    }

    const params = new URLSearchParams()
    for (const anchor of anchors) {
      // Swap the class so an export being refreshed manually is not also auto-refreshed
      anchor.classList.replace('refresh-export-progress', 'updating')
      anchor.style.display = 'none'
      statusOf(anchor).textContent = 'Refreshing ...'
      params.append('export_ids', anchor.dataset.export)
    }

    let statuses
    try {
      const response = await fetch(`${progressUrl}?${params}`, { headers: { Accept: 'application/json' } })
      if (!response.ok) {
        throw new Error(`HTTP ${response.status}`)
      }
      statuses = await response.json()
    } catch {
      for (const anchor of anchors) {
        markPending(anchor, 'Unexpected error ...')
      }
      return
    }

    for (const status of statuses) {
      const anchor = document.querySelector(`a.updating[data-export="${status.export_id}"]`)
      if (!anchor) {
        continue
      }
      if (status.complete) {
        showResult(anchor.parentElement, status)
      } else {
        nothingToRefresh = false
        markPending(anchor, 'Pending ...')
      }
    }
  }

  const autoRefresh = () => {
    if (!nothingToRefresh) {
      refreshExports()
      setTimeout(autoRefresh, refreshEvery)
    }
  }
  setTimeout(autoRefresh, firstRefreshAfter)

  for (const anchor of document.querySelectorAll('a[data-role=refresh-export-progress]')) {
    anchor.addEventListener('click', (event) => {
      event.preventDefault()
      refreshExports(anchor.dataset.export)
    })
  }
})()
