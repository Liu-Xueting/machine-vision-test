<template>
  <el-menu class="topbar-menu" :ellipsis="false" :default-active="activeMenu" :active-text-color="theme" mode="horizontal">
    <sidebar-item :key="route.path + index" v-for="(route, index) in topMenus" :item="route" :base-path="route.path" />

    <el-sub-menu index="more" class="el-sub-menu__hide-arrow" v-if="moreRoutes.length > 0">
      <template #title>
        <span>更多菜单</span>
      </template>
      <sidebar-item :key="route.path + index" v-for="(route, index) in moreRoutes" :item="route" :base-path="route.path" />
    </el-sub-menu>
  </el-menu>
</template>

<script setup>
import SidebarItem from '../Sidebar/SidebarItem';
import { usePermissionStore } from '@/store/modules/permission';

const route = useRoute();
const permissionStore = usePermissionStore();

const sidebarRouters = computed(() => permissionStore.sidebarRouters);
const activeMenu = computed(() => {
  const { meta, path } = route;
  if (meta.activeMenu) {
    return meta.activeMenu;
  }
  return path;
});

const visibleNumber = ref(5);
const topMenus = computed(() => {
  return permissionStore.sidebarRouters.filter((f) => !f.hidden).slice(0, visibleNumber.value);
});
const moreRoutes = computed(() => {
  return permissionStore.sidebarRouters.filter((f) => !f.hidden).slice(visibleNumber.value, sidebarRouters.value.length - visibleNumber.value);
});
function setVisibleNumber() {
  let width = document.body.getBoundingClientRect().width;
  if (width >= 1000) {
    width -= 500;
  }
  visibleNumber.value = parseInt(width / 3 / 45);
}

onMounted(() => {
  window.addEventListener('resize', setVisibleNumber);
});
onBeforeUnmount(() => {
  window.removeEventListener('resize', setVisibleNumber);
});

onMounted(() => {
  setVisibleNumber();
});
</script>

<style lang="scss">
.topbar-menu.el-menu--horizontal {
  display: flex;
  align-items: center;
  width: 100%;
  height: 80px;
  overflow: visible;
  background-color: #0f1828 !important;
  border-bottom: 0 !important;
}

#app .topbar-menu.el-menu--horizontal .el-sub-menu__title,
#app .topbar-menu.el-menu--horizontal .el-menu-item {
  box-sizing: border-box;
  padding: 0 16px !important;
  margin: 0 6px !important;
  border: 1px solid transparent !important;
  border-radius: 8px;
  background: transparent !important;
  color: #d7e1ef !important;
  font-size: 15px;
  font-weight: 600;
  transition:
    background-color 0.18s ease,
    border-color 0.18s ease,
    color 0.18s ease;
}

.topbar-menu.el-menu--horizontal > .el-menu-item::after {
  display: none !important;
}

.topbar-menu.el-menu--horizontal > .el-menu-item:hover,
.topbar-menu.el-menu--horizontal > .el-sub-menu:hover > .el-sub-menu__title {
  background: #1a293c !important;
  color: #20d5c6 !important;
}

.topbar-menu.el-menu--horizontal > .el-menu-item.is-active,
.topbar-menu.el-menu--horizontal > .el-sub-menu.is-active > .el-sub-menu__title {
  border-color: #31526b !important;
  background: #20384b !important;
  color: var(--el-color-primary) !important;
}

.topbar-menu .el-sub-menu .el-sub-menu__icon-arrow {
  margin-left: 8px;
  color: currentColor;
}

.topbar-menu .svg-icon {
  color: #c4d2e3;
}

.el-menu--popup {
  min-width: 220px !important;
  padding: 8px !important;
  border: 1px solid #2a394d !important;
  border-radius: 8px !important;
  background: #172235 !important;
  box-shadow: 0 12px 28px rgb(0 0 0 / 35%) !important;
}

.el-menu--popup .el-menu-item,
.el-menu--popup .el-sub-menu__title {
  height: 46px !important;
  line-height: 44px !important;
  padding: 0 14px !important;
  border: 1px solid transparent !important;
  border-radius: 8px !important;
  background: transparent !important;
  color: #cbd9e8 !important;
  font-size: 14px;
  font-weight: 600;
  transition:
    background-color 0.18s ease,
    border-color 0.18s ease,
    color 0.18s ease;
}

.el-menu--popup .el-menu-item:hover,
.el-menu--popup .el-menu-item:focus,
.el-menu--popup .el-sub-menu__title:hover,
.el-menu--popup .el-sub-menu__title:focus {
  border-color: rgb(32 213 198 / 45%) !important;
  background: #17434b !important;
  color: #20d5c6 !important;
}

.el-menu--popup .el-menu-item.is-active,
.el-menu--popup .el-sub-menu.is-active > .el-sub-menu__title {
  border-color: #31526b !important;
  background: #20384b !important;
  color: var(--el-color-primary) !important;
}

.el-menu--popup .el-menu-item .svg-icon,
.el-menu--popup .el-sub-menu__title .svg-icon {
  color: #b6c8dc;
}

.el-menu--popup .el-menu-item:hover .svg-icon,
.el-menu--popup .el-menu-item.is-active .svg-icon {
  color: var(--el-color-primary);
}

#app .hideSidebar .el-sub-menu.is-active .el-sub-menu__title.el-tooltip__trigger {
  border-color: #31526b !important;
  background: #20384b !important;
  color: var(--el-color-primary) !important;
}
</style>
