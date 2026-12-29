import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { Navigate, Route, Routes } from 'react-router'
import { ApiError } from '@/api/client'
import { Button, ErrorMessage, Loading, Page } from '@/components/ui'
import { EstablishmentPage } from '@/features/admin/EstablishmentPage'
import { EstablishmentsPage } from '@/features/admin/EstablishmentsPage'
import { LegalEntitiesPage } from '@/features/admin/LegalEntitiesPage'
import { ModulesPage } from '@/features/admin/ModulesPage'
import { RequireOrganisation } from '@/features/admin/RequireOrganisation'
import { RolePage, RolesPage } from '@/features/admin/RolesPages'
import { UserPage } from '@/features/admin/UserPage'
import { UsersPage } from '@/features/admin/UsersPage'
import { ChangePasswordForm } from '@/features/account/ChangePasswordForm'
import { HomePage } from '@/features/account/HomePage'
import { ProfilePage } from '@/features/account/ProfilePage'
import { useMe, type Me } from '@/features/auth/api'
import { ApprovalsPage, TemplatesPage } from '@/features/socle/BillingAdminPages'
import { LostItemsPage, WatchlistPage } from '@/features/pms/GuestPages'
import { HousekeepingPage, IssuesPage, MyTasksPage } from '@/features/pms/HousekeepingPages'
import { AgenciesPage } from '@/features/pms/AgenciesPage'
import { ClosurePage, ReportsPage } from '@/features/pms/ClosurePages'
import { GroupPage, GroupsPage, NewGroupPage, WaitlistPage } from '@/features/pms/GroupsPages'
import { PlanningPage } from '@/features/pms/PlanningPage'
import { TodayPage } from '@/features/pms/TodayPage'
import { PreRegistrationPage } from '@/features/pms/PreRegistrationPage'
import { QuotePage } from '@/features/pms/QuotePage'
import { AvailabilityPage, NewReservationPage, ReservationPage, ReservationsPage } from '@/features/pms/ReservationsPages'
import { RoomPage, RoomsPage } from '@/features/pms/RoomsPages'
import { TariffsPage } from '@/features/pms/TariffsPage'
import { RoomTypesPage } from '@/features/pms/RoomTypesPage'
import { AvailabilityPage as SoldOutPage } from '@/features/pos/AvailabilityPage'
import { BillsPage } from '@/features/pos/BillsPage'
import { SalesReportPage, ShiftReportPage } from '@/features/pos/SalesReportPage'
import { FloorPage } from '@/features/pos/FloorPage'
import { MenuPage } from '@/features/pos/MenuPage'
import { OrderPage } from '@/features/pos/OrderPage'
import { OutletsPage } from '@/features/pos/OutletsPage'
import { PinsPage } from '@/features/pos/PinsPage'
import { PlanPage } from '@/features/pos/PlanPage'
import { RecipesPage } from '@/features/pos/RecipesPage'
import { CountPage } from '@/features/inventory/CountPage'
import { CountsPage } from '@/features/inventory/CountsPage'
import { ExpiriesPage } from '@/features/inventory/ExpiriesPage'
import { MovementsPage } from '@/features/inventory/MovementsPage'
import { StockReportPage } from '@/features/inventory/StockReportPage'
import { StockPage } from '@/features/inventory/StockPage'
import { WarehousesPage } from '@/features/inventory/WarehousesPage'
import { BoardPage as PurchaseBoardPage } from '@/features/purchasing/BoardPage'
import { PriceHistoryPage } from '@/features/purchasing/PriceHistoryPage'
import { PurchaseReportPage } from '@/features/purchasing/PurchaseReportPage'
import { InvoicePage as SupplierInvoicePage, NewInvoicePage } from '@/features/purchasing/InvoicePage'
import { CreditNotePage, NewCreditNotePage } from '@/features/purchasing/CreditNotePage'
import { ReturnPage } from '@/features/purchasing/ReturnPage'
import { ReturnsPage } from '@/features/purchasing/ReturnsPage'
import { InvoicesPage as SupplierInvoicesPage } from '@/features/purchasing/InvoicesPage'
import { DirectPurchasePage } from '@/features/purchasing/DirectPurchasePage'
import { OrderPage as PurchaseOrderPage } from '@/features/purchasing/OrderPage'
import { OrdersPage as PurchaseOrdersPage } from '@/features/purchasing/OrdersPage'
import { ReceiptPage as PurchaseReceiptPage } from '@/features/purchasing/ReceiptPage'
import { ReceiptsPage as PurchaseReceiptsPage } from '@/features/purchasing/ReceiptsPage'
import { PurchasingConfigPage } from '@/features/purchasing/PurchasingConfigPage'
import { NewRequestPage, RequestPage } from '@/features/purchasing/RequestPage'
import { RequestsPage } from '@/features/purchasing/RequestsPage'
import { ToOrderPage } from '@/features/purchasing/ToOrderPage'
import { SupplierPage } from '@/features/purchasing/SupplierPage'
import { SupplierPricesPage } from '@/features/purchasing/SupplierPricesPage'
import { CircuitsPage } from '@/features/approvals/CircuitsPage'
import { InboxPage } from '@/features/approvals/InboxPage'
import { SuppliersPage } from '@/features/purchasing/SuppliersPage'
import { PreparationPage } from '@/features/pos/PreparationPage'
import { TableReservationsPage } from '@/features/pos/TableReservationsPage'
import { OfflineLink } from '@/features/pos/offline/OfflineLink'
import { SyncPage } from '@/features/pos/offline/SyncPage'
import { BookingPage as EventBookingPage } from '@/features/events/BookingPage'
import { BookingsPage as EventBookingsPage, NewBookingPage as NewEventBookingPage } from '@/features/events/BookingsPages'
import { CalendarPage as EventCalendarPage } from '@/features/events/CalendarPage'
import { AccountPage as EventAccountPage } from '@/features/events/AccountPage'
import { LodgingPage } from '@/features/events/LodgingPage'
import { DuePage as EventDuePage } from '@/features/events/DuePage'
import { OffersPage as EventOffersPage } from '@/features/events/OffersPage'
import { QuotePage as EventQuotePage } from '@/features/events/QuotePage'
import { SheetPage as EventSheetPage } from '@/features/events/SheetPage'
import { SheetsPage as EventSheetsPage } from '@/features/events/SheetsPage'
import { TeamsPage as EventTeamsPage } from '@/features/events/TeamsPage'
import { TodayPage as EventTodayPage } from '@/features/events/TodayPage'
import { ReportsPage as EventReportsPage } from '@/features/events/ReportsPage'
import { ReviewPage as EventReviewPage } from '@/features/events/ReviewPage'
import { TabPage as EventTabPage } from '@/features/events/TabPage'
import { SpacesPage as EventSpacesPage } from '@/features/events/SpacesPage'
import { ComplaintPage } from '@/features/crm/ComplaintPage'
import { ComplaintsPage } from '@/features/crm/ComplaintsPage'
import { CrmConfigPage } from '@/features/crm/ConfigPage'
import { ConsentsPage } from '@/features/crm/ConsentsPage'
import { DataRequestsPage } from '@/features/crm/DataRequestsPage'
import { CrmDashboardPage } from '@/features/crm/CrmDashboardPage'
import { NewComplaintPage } from '@/features/crm/NewComplaintPage'
import { GuestProfilePage } from '@/features/crm/GuestProfilePage'
import { ProfilesPage } from '@/features/crm/ProfilesPage'
import { SegmentEditorPage } from '@/features/crm/SegmentEditorPage'
import { SegmentPage } from '@/features/crm/SegmentPage'
import { SegmentsPage } from '@/features/crm/SegmentsPage'
import { CampaignEditorPage } from '@/features/crm/CampaignEditorPage'
import { CampaignPage } from '@/features/crm/CampaignPage'
import { CampaignsPage } from '@/features/crm/CampaignsPage'
import { TemplateEditorPage } from '@/features/crm/TemplateEditorPage'
import { MailTemplatesPage } from '@/features/crm/MailTemplatesPage'
import { AutomationEditorPage } from '@/features/crm/AutomationEditorPage'
import { AutomationPage } from '@/features/crm/AutomationPage'
import { AutomationsPage } from '@/features/crm/AutomationsPage'
import { PublicSurveyPage } from '@/features/crm/PublicSurveyPage'
import { LoyaltyAccountPage } from '@/features/crm/LoyaltyAccountPage'
import { LoyaltyPage } from '@/features/crm/LoyaltyPage'
import { CrmReportsPage } from '@/features/crm/CrmReportsPage'
import { LoyaltyValuePage } from '@/features/crm/LoyaltyValuePage'
import { LoyaltyProgramPage } from '@/features/crm/LoyaltyProgramPage'
import { ReviewsPage } from '@/features/crm/ReviewsPage'
import { SurveyDetailPage } from '@/features/crm/SurveyDetailPage'
import { SurveysPage } from '@/features/crm/SurveysPage'
import { PreferencesPage } from '@/features/crm/PreferencesPage'
import { LaundryArticlesPage } from '@/features/laundry/ArticlesPage'
import { LinenBatchPage, LinenBatchesPage } from '@/features/laundry/BatchesPages'
import { LinenBillingPage } from '@/features/laundry/BillingPage'
import { LinenBoardPage } from '@/features/laundry/BoardPage'
import { LinenConfigPage } from '@/features/laundry/ConfigPage'
import { LinenCountPage, LinenCountsPage } from '@/features/laundry/CountsPages'
import { LinenMovementsPage } from '@/features/laundry/MovementsPage'
import { LaundryReportPage } from '@/features/laundry/ReportPage'
import { LaundryTicketPage } from '@/features/laundry/TicketPage'
import { LaundryTicketsPage } from '@/features/laundry/TicketsPage'
import { UniformsPage } from '@/features/laundry/UniformsPage'
import { AbsencesPage } from '@/features/hr/AbsencesPage'
import { AttendancePage } from '@/features/hr/AttendancePage'
import { BalancesPage } from '@/features/hr/BalancesPage'
import { ClockPage } from '@/features/hr/ClockPage'
import { PayItemsPage } from '@/features/hr/PayItemsPage'
import { PayrollPage } from '@/features/hr/PayrollPage'
import { HrConfigPage } from '@/features/hr/ConfigPage'
import { NewContractPage } from '@/features/hr/ContractForm'
import { ContractPage } from '@/features/hr/ContractPage'
import { DeadlinesPage } from '@/features/hr/DeadlinesPage'
import { DirectoryPage } from '@/features/hr/DirectoryPage'
import { EmployeePage } from '@/features/hr/EmployeePage'
import { JourneyPage, JourneysPage } from '@/features/hr/JourneysPage'
import { HrReportsPage } from '@/features/hr/HrReportsPage'
import { NewEmployeePage } from '@/features/hr/NewEmployeePage'
import { OwnPage } from '@/features/hr/OwnPage'
import { PatternsPage } from '@/features/hr/PatternsPage'
import { StaffPlanningPage } from '@/features/hr/PlanningPage'
import { TimesheetsPage } from '@/features/hr/TimesheetsPage'
import { TipsPage } from '@/features/hr/TipsPage'
import { TrainingsPage } from '@/features/hr/TrainingsPage'
import { BoardPage as TechnicalBoardPage } from '@/features/maintenance/BoardPage'
import { CostsPage as MaintenanceCostsPage } from '@/features/maintenance/CostsPage'
import { MaintenanceConfigPage } from '@/features/maintenance/ConfigPage'
import { EquipmentCardPage, EquipmentLabelsPage, EquipmentPage, NewEquipmentPage, ScannedEquipmentPage } from '@/features/maintenance/EquipmentPages'
import { ContractsPage as MaintenanceContractsPage } from '@/features/maintenance/ContractsPage'
import { MyOrderPage, MyOrdersPage } from '@/features/maintenance/field/MyOrdersPages'
import { WorkLink } from '@/features/maintenance/field/WorkLink'
import { OrderPage as WorkOrderPage } from '@/features/maintenance/OrderPage'
import { NewOrderPage as NewWorkOrderPage, OrdersPage as WorkOrdersPage } from '@/features/maintenance/OrdersPages'
import { PlanningPage as TechnicalPlanningPage } from '@/features/maintenance/PlanningPage'
import { NewPlanPage as NewUpkeepPlanPage, PlanPage as UpkeepPlanPage, PlansPage as UpkeepPlansPage } from '@/features/maintenance/PlansPages'
import { ReportPage as ReportProblemPage } from '@/features/maintenance/ReportPage'
import { RequestPage as InterventionPage, RequestsPage as InterventionsPage } from '@/features/maintenance/RequestsPages'
import { AccountsPage } from '@/features/accounting/AccountsPage'
import { AnalyticsPage } from '@/features/accounting/AnalyticsPage'
import { ExportsPage } from '@/features/accounting/ExportsPage'
import { HotelResultPage } from '@/features/accounting/HotelResultPage'
import { AssetCountPage, AssetLabelsPage, ScannedAssetPage } from '@/features/accounting/AssetCountPage'
import { AssetDetailPage, NewAssetPage } from '@/features/accounting/AssetPage'
import { AssetsPage } from '@/features/accounting/AssetsPage'
import { BudgetPage } from '@/features/accounting/BudgetPage'
import { BudgetsPage } from '@/features/accounting/BudgetsPage'
import { ConsolidationDetailPage, ConsolidationsPage } from '@/features/accounting/ConsolidationPage'
import { ForecastPage } from '@/features/accounting/ForecastPage'
import { AgingPage } from '@/features/accounting/AgingPage'
import { AccountLedgerPage, BalancePage } from '@/features/accounting/BalancePage'
import { FinancialStatementsPage } from '@/features/accounting/FinancialStatementsPage'
import { ExpenseDetailPage, NewExpensePage } from '@/features/accounting/ExpensePage'
import { ExpensesPage } from '@/features/accounting/ExpensesPage'
import { SettlementPage } from '@/features/accounting/SettlementPage'
import { SettlementsPage } from '@/features/accounting/SettlementsPage'
import { DocumentsPage as SourceDocumentsPage } from '@/features/accounting/DocumentsPage'
import { DepartmentsPage } from '@/features/accounting/DepartmentsPage'
import { EntriesPage } from '@/features/accounting/EntriesPage'
import { EntryDetailPage, NewEntryPage } from '@/features/accounting/EntryPage'
import { JournalsPage } from '@/features/accounting/JournalsPage'
import { LedgerPage } from '@/features/accounting/LedgerPage'
import { MatchingPage } from '@/features/accounting/MatchingPage'
import { BankPage } from '@/features/accounting/BankPage'
import { BankStatementPage } from '@/features/accounting/BankStatementPage'
import { TaxReturnPage, TaxReturnsPage } from '@/features/accounting/TaxReturnsPage'
import { PartiesPage } from '@/features/accounting/PartiesPage'
import { PeriodsPage } from '@/features/accounting/PeriodsPage'
import { YearClosingPage } from '@/features/accounting/YearClosingPage'
import { RulesPage } from '@/features/accounting/RulesPage'
import { ScheduledPage } from '@/features/pos/ScheduledPage'
import { DevicePage, TerminalsPage } from '@/features/pos/TerminalsPages'
import { CashPage, CashValidationPage } from '@/features/socle/CashPages'
import { CurrenciesPage } from '@/features/socle/CurrenciesPage'
import { DuplicatesPage } from '@/features/socle/DuplicatesPage'
import { GiftCardsPage } from '@/features/socle/GiftCardsPage'
import { ReconciliationPage } from '@/features/socle/ReconciliationPage'
import { RemindersPage } from '@/features/socle/RemindersPage'
import { StatementsPage } from '@/features/socle/StatementsPage'
import { InvoicePage } from '@/features/socle/InvoicePage'
import { InvoicesPage } from '@/features/socle/InvoicesPage'
import {
  PaymentMethodsPage,
  PaymentPage,
  PaymentsPage,
  RefundRequestsPage,
} from '@/features/socle/PaymentsPages'
import { CustomerPage } from '@/features/socle/CustomerPage'
import { TaxesPage } from '@/features/socle/TaxesPage'
import { CustomersPage } from '@/features/socle/CustomersPage'
import {
  ConsoleAuditPage,
  ConsoleCataloguePage,
  ConsoleHome,
  ConsoleOrganisationPage,
  ConsoleOrganisationsPage,
  ConsoleSettingsPage,
  ConsoleStaffPage,
  RequireStaff,
} from '@/features/platform/ConsolePages'
import { EventsPage } from '@/features/settings/EventsPage'
import { JournalPage, OrganisationPage, SupportPage } from '@/features/settings/JournalPages'
import { NotificationsPage } from '@/features/settings/NotificationsPage'
import { OrganisationSettingsPage } from '@/features/settings/SettingsPages'
import { InvitationPage } from '@/features/auth/InvitationPage'
import { LoginPage } from '@/features/auth/LoginPage'
import { ForgotPasswordPage, ResetPasswordPage } from '@/features/auth/PasswordPages'

/** Réserve une page à une personne connectée dont le mot de passe n'est plus provisoire. */
function Private({ render }: { render: (me: Me) => ReactNode }) {
  const { t } = useTranslation()
  const me = useMe()
  if (me.isPending) return <div className="flex justify-center p-10"><Loading /></div>
  if (me.error instanceof ApiError && me.error.status === 403) {
    return <Navigate to="/connexion" replace />
  }
  if (!me.data) {
    return (
      <Page title={t('app.name')}>
        <ErrorMessage error={me.error} />
        <Button onClick={() => void me.refetch()}>{t('common.retry')}</Button>
      </Page>
    )
  }
  if (me.data.must_change_password) {
    // E05 : changement imposé à la première connexion d'un compte local.
    return (
      <Page title={t('forced.title')}>
        <p>{t('forced.intro')}</p>
        <ChangePasswordForm />
      </Page>
    )
  }
  return render(me.data)
}

const CONSOLE_PAGES: [string, (props: { me: Me }) => ReactNode][] = [
  ['/console', ConsoleHome],
  ['/console/organisations', ConsoleOrganisationsPage],
  ['/console/organisations/:id', ConsoleOrganisationPage],
  ['/console/personnel', ConsoleStaffPage],
  ['/console/catalogue', ConsoleCataloguePage],
  ['/console/parametres', ConsoleSettingsPage],
  ['/console/audit', ConsoleAuditPage],
]

const ADMIN_PAGES: [string, () => ReactNode][] = [
  ['/utilisateurs', UsersPage],
  ['/utilisateurs/:id', UserPage],
  ['/roles', RolesPage],
  ['/roles/:id', RolePage],
  ['/etablissements', EstablishmentsPage],
  ['/etablissements/:id', EstablishmentPage],
  ['/modules', ModulesPage],
  ['/entites', LegalEntitiesPage],
  ['/clients', CustomersPage],
  ['/clients/:id', CustomerPage],
  ['/taxes', TaxesPage],
  ['/factures', InvoicesPage],
  ['/encaissements', PaymentsPage],
  ['/encaissements/:id', PaymentPage],
  ['/moyens-paiement', PaymentMethodsPage],
  ['/remboursements', RefundRequestsPage],
  ['/caisse', CashPage],
  ['/caisses-a-valider', CashValidationPage],
  ['/bons-cadeaux', GiftCardsPage],
  ['/types-chambres', RoomTypesPage],
  ['/chambres', RoomsPage],
  ['/chambres/:id', RoomPage],
  ['/salle', FloorPage],
  ['/salle/:id', OrderPage],
  ['/additions', BillsPage],
  ['/rapports-de-vente', SalesReportPage],
  ['/rapports-de-vente/caisse/:id', ShiftReportPage],
  ['/a-emporter', ScheduledPage],
  ['/reservations-tables', TableReservationsPage],
  ['/preparation', PreparationPage],
  ['/synchronisation', SyncPage],
  ['/carte', MenuPage],
  ['/articles-epuises', SoldOutPage],
  ['/recettes', RecipesPage],
  ['/stock', StockPage],
  ['/mouvements-stock', MovementsPage],
  ['/inventaires', CountsPage],
  ['/inventaires/:id', CountPage],
  ['/peremptions', ExpiriesPage],
  ['/rapports-de-stock', StockReportPage],
  ['/depots', WarehousesPage],
  ['/a-approuver', InboxPage],
  ['/circuits-approbation', CircuitsPage],
  ['/suivi-achats', PurchaseBoardPage],
  ['/rapports-achats', PurchaseReportPage],
  ['/historique-prix', PriceHistoryPage],
  ['/demandes-achat', RequestsPage],
  ['/demandes-achat/nouvelle', NewRequestPage],
  ['/demandes-achat/:id', RequestPage],
  ['/demandes-a-commander', ToOrderPage],
  ['/commandes-achat', PurchaseOrdersPage],
  ['/commandes-achat/direct', DirectPurchasePage],
  ['/commandes-achat/:id', PurchaseOrderPage],
  ['/receptions', PurchaseReceiptsPage],
  ['/receptions/:id', PurchaseReceiptPage],
  ['/factures-fournisseurs', SupplierInvoicesPage],
  ['/factures-fournisseurs/nouvelle', NewInvoicePage],
  ['/factures-fournisseurs/:id', SupplierInvoicePage],
  ['/retours-fournisseurs', ReturnsPage],
  ['/retours-fournisseurs/:id', ReturnPage],
  ['/retours-fournisseurs/avoirs/nouveau', NewCreditNotePage],
  ['/retours-fournisseurs/avoirs/:id', CreditNotePage],
  ['/fournisseurs', SuppliersPage],
  ['/fournisseurs/:id', SupplierPage],
  ['/prix-fournisseurs', SupplierPricesPage],
  ['/reglages-achats', PurchasingConfigPage],
  ['/comptabilite', LedgerPage],
  ['/pieces-comptables', SourceDocumentsPage],
  ['/factures-frais', ExpensesPage],
  ['/factures-frais/nouvelle', NewExpensePage],
  ['/factures-frais/:id', ExpenseDetailPage],
  ['/reglements', SettlementsPage],
  ['/reglements/:id', SettlementPage],
  ['/regles-imputation', RulesPage],
  ['/plan-comptable', AccountsPage],
  ['/journaux-comptables', JournalsPage],
  ['/exercices', PeriodsPage],
  ['/cloture-annuelle', YearClosingPage],
  ['/immobilisations', AssetsPage],
  ['/immobilisations/nouvelle', NewAssetPage],
  ['/immobilisations/etiquettes', AssetLabelsPage],
  ['/immobilisations/inventaire', ScannedAssetPage],
  ['/immobilisations/inventaire/:id', AssetCountPage],
  ['/immobilisations/:id', AssetDetailPage],
  ['/banquets', EventCalendarPage],
  ['/banquets/dossiers', EventBookingsPage],
  ['/banquets/dossiers/nouveau', NewEventBookingPage],
  ['/banquets/dossiers/:id', EventBookingPage],
  ['/banquets/dossiers/:id/compte', EventAccountPage],
  ['/banquets/dossiers/:id/chambres', LodgingPage],
  ['/banquets/dossiers/:id/consommations', EventTabPage],
  ['/banquets/dossiers/:id/bilan', EventReviewPage],
  ['/banquets/rapports', EventReportsPage],
  ['/banquets/echeances', EventDuePage],
  ['/banquets/fiches', EventSheetsPage],
  ['/banquets/fiches/:id', EventSheetPage],
  ['/banquets/jour-j', EventTodayPage],
  ['/banquets/equipes', EventTeamsPage],
  ['/banquets/devis/:id', EventQuotePage],
  ['/banquets/espaces', EventSpacesPage],
  ['/banquets/offres', EventOffersPage],
  ['/tableau-technique', TechnicalBoardPage],
  ['/signaler-une-panne', ReportProblemPage],
  ['/demandes-intervention', InterventionsPage],
  ['/demandes-intervention/:id', InterventionPage],
  ['/ordres-de-travail', WorkOrdersPage],
  ['/ordres-de-travail/nouveau', NewWorkOrderPage],
  ['/ordres-de-travail/:id', WorkOrderPage],
  ['/planning-technique', TechnicalPlanningPage],
  ['/equipements', EquipmentPage],
  ['/equipements/nouveau', NewEquipmentPage],
  ['/equipements/etiquettes', EquipmentLabelsPage],
  ['/equipements/scan', ScannedEquipmentPage],
  ['/equipements/:id', EquipmentCardPage],
  ['/plans-entretien', UpkeepPlansPage],
  ['/plans-entretien/nouveau', NewUpkeepPlanPage],
  ['/plans-entretien/:id', UpkeepPlanPage],
  ['/controles', MaintenanceContractsPage],
  ['/mes-ordres', MyOrdersPage],
  ['/mes-ordres/:id', MyOrderPage],
  ['/couts-maintenance', MaintenanceCostsPage],
  ['/reglages-maintenance', MaintenanceConfigPage],
  ['/relation-client', CrmDashboardPage],
  ['/reclamations', ComplaintsPage],
  ['/reclamations/nouvelle', NewComplaintPage],
  ['/reclamations/:id', ComplaintPage],
  ['/historique-clients', ProfilesPage],
  ['/historique-clients/:id', GuestProfilePage],
  ['/segments', SegmentsPage],
  ['/segments/nouveau', SegmentEditorPage],
  ['/segments/:id', SegmentPage],
  ['/segments/:id/modifier', SegmentEditorPage],
  ['/campagnes', CampaignsPage],
  ['/campagnes/nouvelle', CampaignEditorPage],
  ['/campagnes/:id', CampaignPage],
  ['/campagnes/:id/modifier', CampaignEditorPage],
  ['/modeles-messages', MailTemplatesPage],
  ['/modeles-messages/nouveau', TemplateEditorPage],
  ['/modeles-messages/:id', TemplateEditorPage],
  ['/accords', ConsentsPage],
  ['/demandes-donnees', DataRequestsPage],
  ['/messages-automatiques', AutomationsPage],
  ['/messages-automatiques/nouveau', AutomationEditorPage],
  ['/messages-automatiques/:id', AutomationPage],
  ['/messages-automatiques/:id/modifier', AutomationEditorPage],
  ['/fidelite', LoyaltyPage],
  ['/fidelite/:id', LoyaltyAccountPage],
  ['/programme-fidelite', LoyaltyProgramPage],
  ['/avis', ReviewsPage],
  ['/questionnaires', SurveysPage],
  ['/questionnaires/:id', SurveyDetailPage],
  ['/rapports-crm', CrmReportsPage],
  ['/valeur-points', LoyaltyValuePage],
  ['/reglages-crm', CrmConfigPage],
  ['/linge', LinenBoardPage],
  ['/linge/mouvements', LinenMovementsPage],
  ['/linge/lots', LinenBatchesPage],
  ['/linge/lots/:id', LinenBatchPage],
  ['/linge/factures', LinenBillingPage],
  ['/linge/inventaires', LinenCountsPage],
  ['/linge/inventaires/:id', LinenCountPage],
  ['/linge/tickets', LaundryTicketsPage],
  ['/linge/tickets/:id', LaundryTicketPage],
  ['/linge/uniformes', UniformsPage],
  ['/linge/rapports', LaundryReportPage],
  ['/linge/tarif', LaundryArticlesPage],
  ['/reglages-linge', LinenConfigPage],
  ['/salaries', DirectoryPage],
  ['/salaries/nouveau', NewEmployeePage],
  ['/salaries/:id', EmployeePage],
  ['/salaries/:id/contrat', NewContractPage],
  ['/contrats-travail/:id', ContractPage],
  ['/arrivees-departs', JourneysPage],
  ['/arrivees-departs/:id', JourneyPage],
  ['/formations', TrainingsPage],
  ['/pourboires', TipsPage],
  ['/rapports-rh', HrReportsPage],
  ['/echeances-rh', DeadlinesPage],
  ['/reglages-rh', HrConfigPage],
  ['/mon-espace', OwnPage],
  ['/planning-equipe', StaffPlanningPage],
  ['/horaires-types', PatternsPage],
  ['/presences', AttendancePage],
  ['/feuilles-de-temps', TimesheetsPage],
  ['/absences', AbsencesPage],
  ['/compteurs-conges', BalancesPage],
  ['/primes-retenues', PayItemsPage],
  ['/periode-paie', PayrollPage],
  ['/budgets', BudgetsPage],
  ['/budgets/:id', BudgetPage],
  ['/prevision-tresorerie', ForecastPage],
  ['/consolidation', ConsolidationsPage],
  ['/consolidation/:id', ConsolidationDetailPage],
  ['/ecritures', EntriesPage],
  ['/ecritures/nouvelle', NewEntryPage],
  ['/ecritures/:id', EntryDetailPage],
  ['/resultat-hotel', HotelResultPage],
  ['/analytique', AnalyticsPage],
  ['/exports-comptables', ExportsPage],
  ['/balance', BalancePage],
  ['/etats-financiers', FinancialStatementsPage],
  ['/grand-livre/:id', AccountLedgerPage],
  ['/balance-agee', AgingPage],
  ['/lettrage', MatchingPage],
  ['/rapprochement-bancaire', BankPage],
  ['/rapprochement-bancaire/:id', BankStatementPage],
  ['/declarations-taxe', TaxReturnsPage],
  ['/declarations-taxe/:id', TaxReturnPage],
  ['/tiers', PartiesPage],
  ['/services-comptables', DepartmentsPage],
  ['/points-de-vente', OutletsPage],
  ['/points-de-vente/:id/plan', PlanPage],
  ['/terminaux', TerminalsPage],
  ['/cet-appareil', DevicePage],
  ['/codes-pin', PinsPage],
  ['/tarifs', TariffsPage],
  ['/prix', QuotePage],
  ['/disponibilite', AvailabilityPage],
  ['/planning', PlanningPage],
  ['/aujourdhui', TodayPage],
  ['/menage', HousekeepingPage],
  ['/mes-taches', MyTasksPage],
  ['/signalements', IssuesPage],
  ['/cloture', ClosurePage],
  ['/rapports', ReportsPage],
  ['/agences', AgenciesPage],
  ['/vigilance', WatchlistPage],
  ['/objets-trouves', LostItemsPage],
  ['/groupes', GroupsPage],
  ['/groupes/nouveau', NewGroupPage],
  ['/groupes/:id', GroupPage],
  ['/liste-attente', WaitlistPage],
  ['/reservations', ReservationsPage],
  ['/reservations/nouvelle', NewReservationPage],
  ['/reservations/:id', ReservationPage],
  ['/rapprochement', ReconciliationPage],
  ['/relances', RemindersPage],
  ['/releves', StatementsPage],
  ['/clients/doublons', DuplicatesPage],
  ['/factures/:id', InvoicePage],
  ['/approbations', ApprovalsPage],
  ['/modeles-documents', TemplatesPage],
  ['/devises', CurrenciesPage],
  ['/parametres', OrganisationSettingsPage],
  ['/notifications', NotificationsPage],
  ['/journal', JournalPage],
  ['/evenements', EventsPage],
  ['/support', SupportPage],
  ['/organisation', OrganisationPage],
]

export default function App() {
  return (
    <Routes>
      <Route path="/connexion" element={<LoginPage />} />
      <Route path="/mot-de-passe-oublie" element={<ForgotPasswordPage />} />
      <Route path="/reinitialisation/:token" element={<ResetPasswordPage />} />
      <Route path="/invitation/:token" element={<InvitationPage />} />
      <Route path="/pre-enregistrement/:token" element={<PreRegistrationPage />} />
      <Route path="/mes-preferences/:token" element={<PreferencesPage />} />
      <Route path="/questionnaire/:token" element={<PublicSurveyPage />} />
      <Route path="/pointage" element={<ClockPage />} />
      <Route path="/" element={<Private render={(me) => <HomePage me={me} />} />} />
      <Route path="/profil" element={<Private render={(me) => <ProfilePage me={me} />} />} />
      {ADMIN_PAGES.map(([path, Screen]) => (
        <Route
          key={path}
          path={path}
          element={
            <Private
              render={(me) => (
                <RequireOrganisation me={me}>
                  <OfflineLink />
                  <WorkLink />
                  <Screen />
                </RequireOrganisation>
              )}
            />
          }
        />
      ))}
      {CONSOLE_PAGES.map(([path, Screen]) => (
        <Route
          key={path}
          path={path}
          element={
            <Private
              render={(me) => (
                <RequireStaff me={me}>
                  <Screen me={me} />
                </RequireStaff>
              )}
            />
          }
        />
      ))}
      <Route path="*" element={<Navigate to="/" replace />} />
    </Routes>
  )
}
