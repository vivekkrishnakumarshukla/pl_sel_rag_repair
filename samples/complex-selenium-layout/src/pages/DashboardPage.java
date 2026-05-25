package demo.pages;

import demo.ui_base.BasePage;
import org.openqa.selenium.WebDriver;
import org.openqa.selenium.WebElement;
import org.openqa.selenium.support.FindBy;

public class DashboardPage extends BasePage {
    @FindBy(css = ".title") private WebElement pageTitle;
    public DashboardPage(WebDriver driver) { super(driver); }
    public String getDashboardTitle() { return pageTitle.getText(); }
}
