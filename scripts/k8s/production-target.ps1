# The checkout and caller can verify this target, never redirect it.
$productionRepository = 'henryxu1008/edu-homework-grader'
$productionRepositoryId = '803556624'
$productionOwnerId = '6007227'

if (($env:GITHUB_REPOSITORY -and $env:GITHUB_REPOSITORY -cne $productionRepository) -or
    ($env:GITHUB_REPOSITORY_ID -and $env:GITHUB_REPOSITORY_ID -cne $productionRepositoryId) -or
    ($env:GITHUB_REPOSITORY_OWNER_ID -and $env:GITHUB_REPOSITORY_OWNER_ID -cne $productionOwnerId) -or
    ($env:GITHUB_REPOSITORY_OWNER -and $env:GITHUB_REPOSITORY_OWNER -cne $productionRepository.Split('/')[0]) -or
    ($env:GITHUB_SERVER_URL -and $env:GITHUB_SERVER_URL -cne 'https://github.com') -or
    ($env:GH_HOST -and $env:GH_HOST -cne 'github.com')) {
    throw 'Untrusted production repository or GitHub host.'
}

$imagePrefix = "ghcr.io/$productionRepository"
[pscustomobject]@{
    Repository = $productionRepository
    RepositoryId = $productionRepositoryId
    OwnerId = $productionOwnerId
    ImagePrefix = $imagePrefix
    PinnedApiImagePattern = '^' + [regex]::Escape($imagePrefix) + '-api@sha256:[0-9a-f]{64}\z'
}
