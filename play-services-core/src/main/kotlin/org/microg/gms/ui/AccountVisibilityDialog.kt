/*
 * SPDX-License-Identifier: Apache-2.0
 */
package org.microg.gms.ui

import android.accounts.Account
import android.accounts.AccountManager
import android.app.Dialog
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.os.Build
import android.os.Bundle
import android.view.Gravity
import android.view.LayoutInflater
import android.view.View
import android.view.ViewGroup
import android.widget.ArrayAdapter
import android.widget.FrameLayout
import android.widget.ListView
import android.widget.TextView
import android.widget.Toast
import androidx.annotation.RequiresApi
import androidx.appcompat.app.AlertDialog
import androidx.core.os.bundleOf
import androidx.fragment.app.DialogFragment
import androidx.fragment.app.FragmentManager
import androidx.lifecycle.lifecycleScope
import com.google.android.gms.R
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import org.microg.gms.auth.AuthConstants
import org.microg.gms.ui.AccountVisibilityChoice.Result
import org.microg.gms.ui.AccountVisibilityChoice.State
import java.text.Collator

@RequiresApi(Build.VERSION_CODES.O)
class AccountVisibilityDialog : DialogFragment() {
    private data class App(val name: String, val label: String, val uid: Int, val installedAt: Long)
    private lateinit var rows: ArrayAdapter<App>
    private lateinit var empty: TextView
    private var job: Job? = null

    companion object {
        private const val PICKER = "accountVisibilityPicker"
        private const val CONFIRM = "accountVisibilityConfirm"
        private const val PACKAGE = "package"
        private const val UID = "uid"
        private const val INSTALLED = "installedAt"

        fun showForAccount(manager: FragmentManager, name: String) {
            if (!manager.isStateSaved && manager.findFragmentByTag(PICKER) == null) {
                AccountVisibilityDialog().apply { arguments = bundleOf(ARG_ACCOUNT_DETAILS_NAME to name) }
                    .show(manager, PICKER)
            }
        }
    }

    private val account get() = Account(requireArguments().getString(ARG_ACCOUNT_DETAILS_NAME)!!, AuthConstants.DEFAULT_ACCOUNT_TYPE)

    override fun onCreateDialog(savedInstanceState: Bundle?): Dialog {
        val builder = AlertDialog.Builder(requireContext())
            .setTitle(R.string.account_visibility_title)
            .setNegativeButton(android.R.string.cancel, null)
        if (requireArguments().containsKey(PACKAGE)) {
            return builder.setMessage(R.string.account_visibility_loading)
                .setPositiveButton(R.string.account_visibility_show, null).create()
        }

        val context = builder.context
        empty = TextView(context).apply {
            gravity = Gravity.CENTER
            val pad = (24 * resources.displayMetrics.density).toInt()
            setPadding(pad, pad, pad, pad)
            setText(R.string.account_visibility_loading)
        }
        rows = object : ArrayAdapter<App>(context, android.R.layout.simple_list_item_2, android.R.id.text1) {
            override fun getView(position: Int, convertView: View?, parent: ViewGroup): View {
                val view = convertView ?: LayoutInflater.from(context).inflate(android.R.layout.simple_list_item_2, parent, false)
                val app = getItem(position)!!
                view.findViewById<TextView>(android.R.id.text1).text = app.label
                view.findViewById<TextView>(android.R.id.text2).text = app.name
                return view
            }
        }
        val list = ListView(context).apply {
            adapter = rows
            setOnItemClickListener { _, _, position, _ ->
                val app = rows.getItem(position) ?: return@setOnItemClickListener
                val manager = parentFragmentManager
                if (manager.isStateSaved || manager.findFragmentByTag(CONFIRM) != null) return@setOnItemClickListener
                AccountVisibilityDialog().apply {
                    arguments = bundleOf(ARG_ACCOUNT_DETAILS_NAME to this@AccountVisibilityDialog.account.name, PACKAGE to app.name,
                        UID to app.uid, INSTALLED to app.installedAt)
                }.show(manager, CONFIRM)
            }
        }
        return builder.setView(FrameLayout(context).apply {
            addView(list)
            addView(empty)
            list.emptyView = empty
        }).create()
    }

    override fun onStart() {
        super.onStart()
        val ctx = requireContext().applicationContext
        val selectedAccount = account
        val args = requireArguments()
        val pkg = args.getString(PACKAGE)
        job?.cancel()
        if (pkg == null) {
            job = lifecycleScope.launch {
                val apps = withContext(Dispatchers.IO) { checked { appsForAccount(ctx, selectedAccount) } }
                empty.setText(if (apps == null) R.string.account_visibility_error else R.string.account_visibility_empty)
                rows.setNotifyOnChange(false)
                rows.clear()
                if (apps != null) rows.addAll(apps)
                rows.notifyDataSetChanged()
            }
            return
        }
        val alert = requireDialog() as AlertDialog
        val confirm = alert.getButton(AlertDialog.BUTTON_POSITIVE)
        confirm.visibility = View.GONE
        val store = SelectedAccountApp(ctx, selectedAccount, pkg, args.getInt(UID), args.getLong(INSTALLED))
        job = lifecycleScope.launch {
            val snapshot = withContext(Dispatchers.IO) { checked { store.snapshot() } }
            if (snapshot == null || snapshot.second == State.UNAVAILABLE) {
                alert.setMessage(getString(R.string.account_visibility_error))
                return@launch
            }
            val (app, state) = snapshot
            val show = state == State.USER_HIDDEN
            val messageId = when (state) {
                State.USER_HIDDEN -> R.string.account_visibility_question_show
                State.USER_VISIBLE -> R.string.account_visibility_question_hide
                State.FIXED_VISIBLE -> R.string.account_visibility_fixed_visible
                else -> R.string.account_visibility_fixed_hidden
            }
            alert.setMessage(getString(R.string.account_visibility_confirmation, app.label, app.name,
                selectedAccount.name, getString(messageId)))
            if (state != State.USER_HIDDEN && state != State.USER_VISIBLE) return@launch
            confirm.setText(if (show) R.string.account_visibility_show else R.string.account_visibility_hide)
            confirm.isEnabled = true
            confirm.visibility = View.VISIBLE
            confirm.setOnClickListener {
                confirm.isEnabled = false
                lifecycleScope.launch {
                    val result = withContext(Dispatchers.IO) { checked { AccountVisibilityChoice.apply(store, show) } }
                    if (result == null || result == Result.UNCONFIRMED) {
                        confirm.visibility = View.GONE
                        alert.setMessage(getString(R.string.account_visibility_change_failed))
                    } else {
                        Toast.makeText(ctx, if (show) R.string.account_visibility_shown else R.string.account_visibility_hidden,
                            Toast.LENGTH_SHORT).show()
                        dismissAllowingStateLoss()
                    }
                }
            }
        }
    }

    override fun onStop() {
        job?.cancel()
        super.onStop()
    }

    private fun installedApp(ctx: Context, name: String): App? {
        if (name == ctx.packageName || name == "android" || name == AccountManager.PACKAGE_NAME_KEY_LEGACY_VISIBLE ||
            name == AccountManager.PACKAGE_NAME_KEY_LEGACY_NOT_VISIBLE) return null
        val pm = ctx.packageManager
        val info = try { pm.getPackageInfo(name, 0) } catch (_: PackageManager.NameNotFoundException) { return null }
        val app = info.applicationInfo ?: return null
        // App labels are not authoritative. Keep them single-line and show the unmodified package below.
        val label = app.loadLabel(pm).toString().filterNot {
            it.isISOControl() || Character.getType(it) == Character.FORMAT.toInt() || it == '\u2028' || it == '\u2029'
        }.trim().take(100).ifEmpty { name }
        return App(info.packageName, label, app.uid, info.firstInstallTime)
    }

    private fun appsForAccount(ctx: Context, account: Account): List<App> {
        val am = AccountManager.get(ctx)
        if (!am.getAccountsByType(account.type).contains(account)) throw IllegalArgumentException()
        val intent = Intent(Intent.ACTION_MAIN).addCategory(Intent.CATEGORY_LAUNCHER)
        val packages = ctx.packageManager.queryIntentActivities(intent, 0).mapTo(mutableSetOf()) { it.activityInfo.packageName }
        // Previously configured apps remain reachable for revocation even if they remove their launcher.
        packages.addAll(am.getPackagesAndVisibilityForAccount(account).keys)
        val collator = Collator.getInstance()
        return packages.mapNotNull { installedApp(ctx, it) }.sortedWith { a, b ->
            val byLabel = collator.compare(a.label, b.label)
            if (byLabel == 0) a.name.compareTo(b.name) else byLabel
        }
    }

    private inner class SelectedAccountApp(
        val ctx: Context, val account: Account, val pkg: String, val uid: Int, val installed: Long
    ) : AccountVisibilityChoice.Store {
        private val am = AccountManager.get(ctx)

        fun snapshot(): Pair<App, State>? {
            val app = installedApp(ctx, pkg)?.takeIf { it.uid == uid && it.installedAt == installed } ?: return null
            if (!am.getAccountsByType(account.type).contains(account)) return null
            return app to when (am.getAccountVisibility(account, pkg)) {
                AccountManager.VISIBILITY_USER_MANAGED_VISIBLE -> State.USER_VISIBLE
                AccountManager.VISIBILITY_USER_MANAGED_NOT_VISIBLE -> State.USER_HIDDEN
                AccountManager.VISIBILITY_VISIBLE -> State.FIXED_VISIBLE
                AccountManager.VISIBILITY_NOT_VISIBLE -> State.FIXED_HIDDEN
                else -> State.UNAVAILABLE
            }
        }

        override fun read() = snapshot()?.second ?: State.UNAVAILABLE

        override fun writeUserVisible(visible: Boolean): Boolean =
            am.setAccountVisibility(account, pkg, if (visible) AccountManager.VISIBILITY_USER_MANAGED_VISIBLE
                else AccountManager.VISIBILITY_USER_MANAGED_NOT_VISIBLE)
    }

    private inline fun <T> checked(block: () -> T): T? = try {
        block()
    } catch (_: SecurityException) {
        null
    } catch (_: IllegalArgumentException) {
        null
    }
}
