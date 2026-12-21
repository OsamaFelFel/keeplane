import { expect, test } from '@playwright/test'
import { adminApi, change, readJson, signInAtScreen, suffix } from './support/keeplane'
import {
  addClass, classMode, classNamed, createDeveloper, registerProject, removeClassNamed, removeDeveloper,
  restoreClassMode, setClassMode, type Developer,
} from './support/classes-audit'

// EE-28 (E2E-28), Spec 005 ST18: "A class in use". Data classes are on, a class
// exists and a project uses it (the Given, through the admin API; the project is
// registered by a temporary developer as the command does). At the Data classes
// screen the admin tries to remove the class. Keeplane keeps it and says
// projects still use it. Then the project's class is cleared (API) and the class
// is removed. Keeplane has no way to remove a project, so the project's record
// (ee28-project-<tag>) stays, with no class. A second test removes a class no
// project uses at the screen.

test('EE-28: a class that a project uses is kept and Keeplane says projects still use it', async ({ page }) => {
  const admin = await adminApi()
  const tag = suffix()
  const className = `Ee28 ${tag}`
  const projectName = `ee28-project-${tag}`
  const originalMode = await classMode(admin)
  let developer: Developer | null = null
  let projectId: string | null = null
  let classId: string | null = null
  try {
    expect(originalMode, 'data classes are off before this test (see the order rule in tests/e2e/user-story-cases.md)').toBe(false)
    await setClassMode(admin, true)
    classId = await addClass(admin, className)
    developer = await createDeveloper(admin, 'ee28-dev')
    projectId = await registerProject(developer, projectName)
    const assigned = await change(admin, 'PUT', `/api/projects/${projectId}/class`, { class_id: classId })
    expect(assigned.status(), 'setting the project class: ' + await assigned.text()).toBe(200)
    expect((await classNamed(admin, className))?.project_count, 'one project uses the class').toBe(1)

    await signInAtScreen(page)
    await page.goto('/app/data-classes')
    const table = page.getByRole('region', { name: 'Data classes table' })
    const row = table.getByRole('row').filter({ has: page.getByRole('cell', { name: className, exact: true }) })
    await expect(row.getByRole('cell').nth(2)).toHaveText('1')

    // When: Edit, Remove class, and confirm the removal.
    await row.getByRole('button', { name: 'Edit' }).click()
    await page.getByRole('dialog', { name: `Edit ${className}` }).getByRole('button', { name: 'Remove class' }).click()
    const confirm = page.getByRole('dialog', { name: 'Remove class?' })
    await expect(confirm).toContainText(`Remove ${className}?`)
    await confirm.getByRole('button', { name: 'Remove class' }).click()

    // Then: Keeplane keeps the class and says projects still use it.
    await expect(confirm.getByRole('alert')).toHaveText('Projects still use this class')
    await confirm.getByRole('button', { name: 'Cancel' }).click()
    await page.getByRole('dialog', { name: `Edit ${className}` }).getByRole('button', { name: 'Cancel' }).click()
    await expect(page.getByRole('dialog')).toHaveCount(0)
    await page.reload()
    await expect(row.getByRole('cell').nth(2)).toHaveText('1')
    const kept = await classNamed(admin, className)
    expect(kept?.id, 'the class is kept').toBe(classId)
    const stored = await readJson(admin, `/api/projects/${projectId}/class`)
    expect(stored.data_class, 'the project still has the class').toEqual({ id: classId, name: className })
  } finally {
    const failures: string[] = []
    if (projectId) {
      const cleared = await change(admin, 'PUT', `/api/projects/${projectId}/class`, { class_id: null })
      if (cleared.status() !== 200) failures.push('project class clear returned ' + cleared.status())
    }
    await removeClassNamed(admin, className, failures)
    await removeDeveloper(admin, developer, failures)
    await restoreClassMode(admin, originalMode, failures)
    await admin.dispose()
    expect(failures, 'restore').toEqual([])
  }
})

test('EE-28: a class that no project uses is removed at the screen', async ({ page }) => {
  const admin = await adminApi()
  const className = `Ee28u ${suffix()}`
  const originalMode = await classMode(admin)
  try {
    expect(originalMode, 'data classes are off before this test (see the order rule in tests/e2e/user-story-cases.md)').toBe(false)
    await setClassMode(admin, true)
    await addClass(admin, className)
    await signInAtScreen(page)
    await page.goto('/app/data-classes')
    const row = page.getByRole('region', { name: 'Data classes table' }).getByRole('row')
      .filter({ has: page.getByRole('cell', { name: className, exact: true }) })
    await expect(row.getByRole('cell').nth(2)).toHaveText('0')
    await row.getByRole('button', { name: 'Edit' }).click()
    await page.getByRole('dialog', { name: `Edit ${className}` }).getByRole('button', { name: 'Remove class' }).click()
    await page.getByRole('dialog', { name: 'Remove class?' }).getByRole('button', { name: 'Remove class' }).click()
    await expect(page.getByRole('status')).toHaveText(`Removed ${className}.`)
    await expect(page.getByRole('dialog')).toHaveCount(0)
    await expect(row).toHaveCount(0)
    expect(await classNamed(admin, className), 'the class is gone').toBeUndefined()
  } finally {
    const failures: string[] = []
    await removeClassNamed(admin, className, failures)
    await restoreClassMode(admin, originalMode, failures)
    await admin.dispose()
    expect(failures, 'restore').toEqual([])
  }
})
