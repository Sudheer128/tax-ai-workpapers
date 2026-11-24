// Metro config: resolve the shared API client/types package (packages/shared-ts).
// apps/mobile depends on it as "file:../../packages/shared-ts", so npm links
// node_modules/@taxai/shared-ts -> packages/shared-ts. Metro only transpiles files inside its
// watch folders, so the package's real directory is watched, and modules imported from it
// (it has no runtime deps) are resolved from this app's node_modules only.
const path = require("path");
const { getDefaultConfig } = require("expo/metro-config");

const projectRoot = __dirname;
const sharedRoot = path.resolve(projectRoot, "../../packages/shared-ts");

const config = getDefaultConfig(projectRoot);

config.watchFolders = [...new Set([...(config.watchFolders ?? []), sharedRoot])];
config.resolver.nodeModulesPaths = [path.resolve(projectRoot, "node_modules")];
// Never pick up a second copy of react / react-native from packages/*/node_modules.
config.resolver.disableHierarchicalLookup = true;
config.resolver.unstable_enableSymlinks = true;

module.exports = config;
